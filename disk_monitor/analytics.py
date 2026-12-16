"""Shared capacity analytics, forecasting, and server health classification."""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta

from disk_monitor.evaluator import evaluate_rules_with_state
from disk_monitor.forecasting import CapacityForecast, forecast_fleet
from disk_monitor.models import (
    Alert,
    FleetSummary,
    HealthStatus,
    HealthThresholds,
    HostSummary,
    InputValidationError,
    Rule,
    RuleType,
    Severity,
    Snapshot,
)

MAX_FORECAST_HORIZON_DAYS = 36500
DEFAULT_ANOMALY_Z_THRESHOLD = 2.0
DEFAULT_ANOMALY_MIN_HISTORY = 3
DEFAULT_ANOMALY_WINDOW = 7


@dataclass(frozen=True, slots=True)
class GrowthAnomaly:
    """Statistical unusual storage growth event detected via Z-score analysis."""

    host: str
    date: date
    actual_growth_gb: float
    historical_mean_gb: float
    historical_std_gb: float
    z_score: float
    threshold_z: float
    reason: str


@dataclass(frozen=True, slots=True)
class HostAnomalyStatus:
    """Statistical anomaly summary for a single host (separate from rule alerts)."""

    host: str
    status: str
    observation_count: int
    note: str
    anomalies: tuple[GrowthAnomaly, ...]


@dataclass(frozen=True, slots=True)
class HostSeriesPoint:
    """Single chronological data point with actual measurements and derived estimates."""

    date: date
    used_gb: float
    total_gb: float
    free_gb: float
    utilization_pct: float
    inode_pct: float
    daily_growth_gb: float | None
    estimated_days_to_full: float | None


@dataclass(frozen=True, slots=True)
class AnalyticsBundle:
    """Complete analytics payload shared by CLI, TUI, GUI, and report exports."""

    fleet: FleetSummary
    hosts: list[HostSummary]
    alerts: list[Alert]
    alerts_by_date: dict[date, int]
    alerts_by_rule_type: dict[RuleType, int]
    alerts_by_severity: dict[Severity, int]
    hosts_at_risk: list[HostSummary]
    thresholds: HealthThresholds
    anomaly_statuses: list[HostAnomalyStatus]
    anomalies: list[GrowthAnomaly]
    forecasts: list[CapacityForecast]
    z_threshold: float


def compute_moving_mean_std(values: Sequence[float]) -> tuple[float, float]:
    """Compute arithmetic mean and population standard deviation for a non-empty sequence."""
    if not values:
        raise ValueError("Cannot compute mean and standard deviation of an empty sequence.")
    mean = sum(values) / len(values)
    variance = sum((val - mean) ** 2 for val in values) / len(values)
    return mean, math.sqrt(variance)


def compute_z_score(value: float, mean: float, std: float) -> float | None:
    """Return Z-score (value - mean) / std, or None when std is zero."""
    if std <= 1e-12:
        return None
    return (value - mean) / std


def detect_host_growth_anomalies(
    host: str,
    snapshots: Sequence[Snapshot],
    *,
    z_threshold: float = DEFAULT_ANOMALY_Z_THRESHOLD,
    min_history: int = DEFAULT_ANOMALY_MIN_HISTORY,
    window_size: int = DEFAULT_ANOMALY_WINDOW,
) -> HostAnomalyStatus:
    """Detect unusual storage growth spikes using trailing moving average and Z-score."""
    if z_threshold <= 0.0 or not math.isfinite(z_threshold):
        raise InputValidationError(f"Anomaly Z-score threshold must be > 0, got {z_threshold}.")

    transitions: list[tuple[date, float]] = []
    for idx in range(1, len(snapshots)):
        prev = snapshots[idx - 1]
        curr = snapshots[idx]
        delta_days = (curr.date - prev.date).days
        if delta_days > 0:
            transitions.append((curr.date, (curr.used_gb - prev.used_gb) / delta_days))

    if len(transitions) <= min_history:
        return HostAnomalyStatus(
            host=host,
            status="Insufficient Data",
            observation_count=len(transitions),
            note=(
                f"Need at least {min_history + 1} daily growth transitions "
                f"({min_history + 2} snapshots); observed {len(transitions)}."
            ),
            anomalies=(),
        )

    detected: list[GrowthAnomaly] = []
    zero_std_count = 0

    for idx in range(min_history, len(transitions)):
        obs_date, actual_growth = transitions[idx]
        start = max(0, idx - window_size)
        baseline = [val for _, val in transitions[start:idx]]
        mean, std = compute_moving_mean_std(baseline)
        z_score = compute_z_score(actual_growth, mean, std)
        if z_score is None:
            zero_std_count += 1
            continue
        if z_score > z_threshold:
            reason = (
                f"Growth of {actual_growth:+.2f} GB/day exceeded historical moving average "
                f"{mean:+.2f} GB/day (std {std:.2f}) with Z-score {z_score:.2f} > {z_threshold:.2f}."
            )
            detected.append(
                GrowthAnomaly(
                    host=host,
                    date=obs_date,
                    actual_growth_gb=actual_growth,
                    historical_mean_gb=mean,
                    historical_std_gb=std,
                    z_score=z_score,
                    threshold_z=z_threshold,
                    reason=reason,
                )
            )

    if detected:
        status = "Anomalies Detected"
        note = f"Flagged {len(detected)} unusual growth event(s) (Z > {z_threshold:.2f})."
    elif zero_std_count == (len(transitions) - min_history):
        status = "Normal (Zero Variance)"
        note = "Baseline growth had zero standard deviation; Z-score skipped safely."
    else:
        status = "Normal"
        note = f"All {len(transitions) - min_history} evaluated transition(s) within Z <= {z_threshold:.2f}."

    return HostAnomalyStatus(
        host=host,
        status=status,
        observation_count=len(transitions),
        note=note,
        anomalies=tuple(detected),
    )


def detect_fleet_anomalies(
    snapshots_by_host: Mapping[str, Sequence[Snapshot]],
    *,
    z_threshold: float = DEFAULT_ANOMALY_Z_THRESHOLD,
    min_history: int = DEFAULT_ANOMALY_MIN_HISTORY,
    window_size: int = DEFAULT_ANOMALY_WINDOW,
) -> tuple[list[HostAnomalyStatus], list[GrowthAnomaly]]:
    """Run statistical growth anomaly detection across all hosts."""
    statuses: list[HostAnomalyStatus] = []
    all_anomalies: list[GrowthAnomaly] = []
    for host in sorted(snapshots_by_host):
        snaps = snapshots_by_host[host]
        if not snaps:
            continue
        host_status = detect_host_growth_anomalies(
            host,
            snaps,
            z_threshold=z_threshold,
            min_history=min_history,
            window_size=window_size,
        )
        statuses.append(host_status)
        all_anomalies.extend(host_status.anomalies)
    all_anomalies.sort(key=lambda item: (item.date, item.host))
    return statuses, all_anomalies


def classify_host_health(
    latest: Snapshot,
    estimated_days_to_full: float | None,
    thresholds: HealthThresholds = HealthThresholds(),
) -> HealthStatus:
    """Classify server capacity health independently of monitoring rules."""
    util = latest.utilization_pct
    if (
        util >= thresholds.critical_utilization_pct
        or latest.inode_pct >= thresholds.critical_inode_pct
        or (
            estimated_days_to_full is not None
            and estimated_days_to_full <= thresholds.critical_days_to_full
        )
    ):
        return HealthStatus.CRITICAL

    if (
        util >= thresholds.warning_utilization_pct
        or latest.inode_pct >= thresholds.warning_inode_pct
        or (
            estimated_days_to_full is not None
            and estimated_days_to_full <= thresholds.warning_days_to_full
        )
    ):
        return HealthStatus.WARNING

    return HealthStatus.HEALTHY


def compute_host_series(snapshots: Sequence[Snapshot]) -> list[HostSeriesPoint]:
    """Build chronological time-series points for a host."""
    points: list[HostSeriesPoint] = []
    prev: Snapshot | None = None
    for curr in snapshots:
        if prev is None:
            growth: float | None = None
        else:
            delta_days = (curr.date - prev.date).days
            growth = (curr.used_gb - prev.used_gb) / delta_days

        if curr.free_gb <= 0.0:
            days_left: float | None = 0.0
        elif growth is None:
            days_left = None
        elif growth <= 0.0:
            days_left = math.inf
        else:
            days_left = curr.free_gb / growth

        points.append(
            HostSeriesPoint(
                date=curr.date,
                used_gb=curr.used_gb,
                total_gb=curr.total_gb,
                free_gb=curr.free_gb,
                utilization_pct=curr.utilization_pct,
                inode_pct=curr.inode_pct,
                daily_growth_gb=growth,
                estimated_days_to_full=days_left,
            )
        )
        prev = curr
    return points


def _safe_predicted_full_date(latest_date: date, days_to_full: float | None) -> date | None:
    """Project a calendar full date when days_to_full is finite and within 100 years."""
    if days_to_full is None or not math.isfinite(days_to_full):
        return None
    if days_to_full <= 0.0:
        return latest_date
    if days_to_full > MAX_FORECAST_HORIZON_DAYS:
        return None
    return latest_date + timedelta(days=math.ceil(days_to_full))


def compute_host_summary(
    host: str,
    snapshots: Sequence[Snapshot],
    host_alerts: Sequence[Alert],
    active_alerts_count: int,
    thresholds: HealthThresholds = HealthThresholds(),
) -> HostSummary:
    """Compute actual snapshot metrics and linear forecast estimates for a host."""
    latest = snapshots[-1]
    latest_growth: float | None = None
    avg_growth: float | None = None

    if len(snapshots) >= 2:
        prev = snapshots[-2]
        latest_growth = (latest.used_gb - prev.used_gb) / (latest.date - prev.date).days
        first = snapshots[0]
        total_span = (latest.date - first.date).days
        if total_span > 0:
            avg_growth = (latest.used_gb - first.used_gb) / total_span

    if latest.free_gb <= 0.0:
        estimated_days: float | None = 0.0
    elif avg_growth is None:
        estimated_days = None
    elif avg_growth <= 0.0:
        estimated_days = math.inf
    else:
        estimated_days = latest.free_gb / avg_growth

    health = classify_host_health(latest, estimated_days, thresholds)
    predicted_date = _safe_predicted_full_date(latest.date, estimated_days)

    return HostSummary(
        host=host,
        latest_date=latest.date,
        used_gb=latest.used_gb,
        total_gb=latest.total_gb,
        free_gb=latest.free_gb,
        utilization_pct=latest.utilization_pct,
        inode_pct=latest.inode_pct,
        latest_daily_growth_gb=latest_growth,
        average_daily_growth_gb=avg_growth,
        estimated_days_to_full=estimated_days,
        predicted_full_date=predicted_date,
        health=health,
        active_alerts_count=active_alerts_count,
        total_alerts_count=len(host_alerts),
        snapshot_count=len(snapshots),
    )


def _risk_sort_key(summary: HostSummary) -> tuple[int, float, float, str]:
    """Order at-risk hosts by severity, lowest days-to-full, highest utilization, then host."""
    rank = {
        HealthStatus.CRITICAL: 0,
        HealthStatus.WARNING: 1,
        HealthStatus.HEALTHY: 2,
    }[summary.health]
    days = (
        summary.estimated_days_to_full
        if summary.estimated_days_to_full is not None
        else math.inf
    )
    return (rank, days, -summary.utilization_pct, summary.host)


def build_analytics_bundle(
    snapshots_by_host: Mapping[str, Sequence[Snapshot]],
    rules: Sequence[Rule],
    thresholds: HealthThresholds = HealthThresholds(),
    *,
    z_threshold: float = DEFAULT_ANOMALY_Z_THRESHOLD,
) -> AnalyticsBundle:
    """Run rule evaluation and compute fleet/host summaries, anomalies, and forecasts."""
    alerts, active_by_host = evaluate_rules_with_state(snapshots_by_host, rules)

    alerts_by_host: dict[str, list[Alert]] = defaultdict(list)
    alerts_by_date_counter: Counter[date] = Counter()
    alerts_by_type_counter: Counter[RuleType] = Counter()
    alerts_by_sev_counter: Counter[Severity] = Counter()

    for alert in alerts:
        alerts_by_host[alert.host].append(alert)
        alerts_by_date_counter[alert.date] += 1
        alerts_by_type_counter[alert.rule_type] += 1
        alerts_by_sev_counter[alert.severity] += 1

    host_summaries: list[HostSummary] = []
    for host in sorted(snapshots_by_host):
        snaps = snapshots_by_host[host]
        if not snaps:
            continue
        host_summaries.append(
            compute_host_summary(
                host=host,
                snapshots=snaps,
                host_alerts=alerts_by_host[host],
                active_alerts_count=active_by_host.get(host, 0),
                thresholds=thresholds,
            )
        )

    total_servers = len(host_summaries)
    healthy = sum(1 for h in host_summaries if h.health is HealthStatus.HEALTHY)
    warning = sum(1 for h in host_summaries if h.health is HealthStatus.WARNING)
    critical = sum(1 for h in host_summaries if h.health is HealthStatus.CRITICAL)

    total_used = sum(h.used_gb for h in host_summaries)
    total_cap = sum(h.total_gb for h in host_summaries)
    total_avail = sum(h.free_gb for h in host_summaries)
    avg_util = (
        sum(h.utilization_pct for h in host_summaries) / total_servers
        if total_servers > 0
        else 0.0
    )
    latest_date = max((h.latest_date for h in host_summaries), default=None)

    fleet = FleetSummary(
        total_servers=total_servers,
        healthy_servers=healthy,
        warning_servers=warning,
        critical_servers=critical,
        average_utilization_pct=avg_util,
        total_used_gb=total_used,
        total_capacity_gb=total_cap,
        total_available_gb=total_avail,
        active_alerts=sum(active_by_host.values()),
        total_alerts=len(alerts),
        latest_snapshot_date=latest_date,
    )

    hosts_at_risk = sorted(
        (h for h in host_summaries if h.health is not HealthStatus.HEALTHY),
        key=_risk_sort_key,
    )
    anomaly_statuses, anomalies = detect_fleet_anomalies(
        snapshots_by_host,
        z_threshold=z_threshold,
    )
    forecasts = forecast_fleet(snapshots_by_host)

    return AnalyticsBundle(
        fleet=fleet,
        hosts=host_summaries,
        alerts=alerts,
        alerts_by_date=dict(sorted(alerts_by_date_counter.items())),
        alerts_by_rule_type={rt: alerts_by_type_counter[rt] for rt in RuleType},
        alerts_by_severity={sev: alerts_by_sev_counter[sev] for sev in Severity},
        hosts_at_risk=hosts_at_risk,
        thresholds=thresholds,
        anomaly_statuses=anomaly_statuses,
        anomalies=anomalies,
        forecasts=forecasts,
        z_threshold=z_threshold,
    )

