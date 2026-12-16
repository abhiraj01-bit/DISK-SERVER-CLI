"""Rule evaluation engine with streak detection, first-trigger, and hysteresis state tracking."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence

from disk_monitor.models import Alert, Rule, RuleType, Snapshot, TriggerMode


def _compute_daily_growth(prev: Snapshot | None, curr: Snapshot) -> float | None:
    """Compute daily disk growth in GB/day from consecutive host snapshots."""
    if prev is None:
        return None
    delta_days = (curr.date - prev.date).days
    return (curr.used_gb - prev.used_gb) / delta_days


def _compute_metric(rule_type: RuleType, prev: Snapshot | None, curr: Snapshot) -> float | None:
    """Compute the metric value for a rule on the current snapshot."""
    if rule_type is RuleType.UTILIZATION_PCT:
        return curr.utilization_pct
    if rule_type is RuleType.INODE_DIVERGENCE:
        return curr.inode_pct - curr.utilization_pct
    if rule_type is RuleType.DAILY_GROWTH_GB:
        return _compute_daily_growth(prev, curr)
    if rule_type is RuleType.DAYS_TO_FULL:
        if curr.free_gb <= 0.0:
            return 0.0
        growth = _compute_daily_growth(prev, curr)
        if growth is None:
            return None
        if growth <= 0.0:
            return math.inf
        return curr.free_gb / growth
    raise ValueError(f"Unsupported rule type: {rule_type}")


def _is_breach(rule: Rule, value: float) -> bool:
    """Return True if the computed metric breaches the rule threshold."""
    if rule.type is RuleType.DAYS_TO_FULL:
        return value <= rule.threshold
    return value >= rule.threshold


def _is_recovered(rule: Rule, value: float) -> bool:
    """Return True if a metric has recovered past the hysteresis threshold."""
    assert rule.recovery_threshold is not None
    if rule.type is RuleType.DAYS_TO_FULL:
        return value >= rule.recovery_threshold
    return value <= rule.recovery_threshold


def _format_message(rule: Rule, curr: Snapshot, value: float) -> str:
    """Build a human-readable diagnostic message for an alert."""
    if rule.type is RuleType.UTILIZATION_PCT:
        return f"Disk utilization {value:.2f}% >= {rule.threshold:.2f}%"
    if rule.type is RuleType.DAILY_GROWTH_GB:
        return f"Daily growth {value:.2f} GB/day >= {rule.threshold:.2f} GB/day"
    if rule.type is RuleType.DAYS_TO_FULL:
        return f"Estimated {value:.2f} days to full <= {rule.threshold:.2f} days"
    if rule.type is RuleType.INODE_DIVERGENCE:
        return (
            f"Inode divergence {value:.2f}% >= {rule.threshold:.2f}% "
            f"(inode={curr.inode_pct:.2f}%, disk={curr.utilization_pct:.2f}%)"
        )
    raise ValueError(f"Unsupported rule type: {rule.type}")


def _evaluate_host_rule(snapshots: Sequence[Snapshot], rule: Rule) -> tuple[list[Alert], bool]:
    """Evaluate a single rule across one host's snapshots and return (alerts, currently_active)."""
    alerts: list[Alert] = []
    active = False
    streak = 0
    prev: Snapshot | None = None
    latest_breached = False

    for curr in snapshots:
        value = _compute_metric(rule.type, prev, curr)
        prev = curr
        if value is None:
            streak = 0
            latest_breached = False
            continue

        raw_breached = _is_breach(rule, value)
        streak = streak + 1 if raw_breached else 0
        breached = raw_breached and (streak >= rule.streak_days)
        latest_breached = breached
        should_emit = False

        if rule.mode is TriggerMode.ALWAYS:
            should_emit = breached
        elif rule.mode is TriggerMode.FIRST_TRIGGER:
            if not active and breached:
                should_emit = True
                active = True
            elif active and not breached:
                active = False
        elif rule.mode is TriggerMode.HYSTERESIS:
            if not active and breached:
                should_emit = True
                active = True
            elif active and _is_recovered(rule, value):
                active = False

        if should_emit:
            alerts.append(
                Alert(
                    date=curr.date,
                    rule_id=rule.id,
                    host=curr.host,
                    rule_type=rule.type,
                    metric_value=value,
                    threshold=rule.threshold,
                    message=_format_message(rule, curr, value),
                    severity=rule.severity,
                )
            )

    currently_active = latest_breached if rule.mode is TriggerMode.ALWAYS else active
    return alerts, currently_active


def evaluate_rules_with_state(
    snapshots_by_host: Mapping[str, Sequence[Snapshot]],
    rules: Sequence[Rule],
) -> tuple[list[Alert], dict[str, int]]:
    """Evaluate all enabled rules and return (sorted_alerts, active_alert_counts_by_host)."""
    alerts: list[Alert] = []
    active_by_host: dict[str, int] = {host: 0 for host in snapshots_by_host}

    for host, snapshots in snapshots_by_host.items():
        for rule in rules:
            if not rule.enabled:
                continue
            host_alerts, is_active = _evaluate_host_rule(snapshots, rule)
            alerts.extend(host_alerts)
            if is_active:
                active_by_host[host] += 1

    alerts.sort(key=lambda alert: (alert.date, alert.rule_id, alert.host))
    return alerts, active_by_host


def evaluate_rules(
    snapshots_by_host: Mapping[str, Sequence[Snapshot]],
    rules: Sequence[Rule],
) -> list[Alert]:
    """Evaluate all enabled rules across all hosts and return deterministically sorted alerts."""
    alerts, _ = evaluate_rules_with_state(snapshots_by_host, rules)
    return alerts
