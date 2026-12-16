"""Understandable linear capacity forecasting with 7, 15, and 30-day estimates."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta

from disk_monitor.models import Snapshot

FORECAST_HORIZONS: tuple[int, ...] = (7, 15, 30)
MAX_CALENDAR_HORIZON_DAYS = 36500
FORECAST_DISCLAIMER = (
    "Estimate only based on historical average positive daily growth; "
    "not a guaranteed prediction."
)


@dataclass(frozen=True, slots=True)
class HorizonProjection:
    """Projected usage at a future horizon (e.g., 7, 15, or 30 days)."""

    horizon_days: int
    projected_used_gb: float
    projected_utilization_pct: float
    exceeds_capacity: bool


@dataclass(frozen=True, slots=True)
class CapacityForecast:
    """Linear capacity forecast for a single host."""

    host: str
    as_of_date: date
    total_capacity_gb: float
    used_capacity_gb: float
    remaining_capacity_gb: float
    current_utilization_pct: float
    positive_growth_total_gb: float
    observed_transitions: int
    average_daily_growth_gb: float | None
    estimated_days_to_full: float | None
    estimated_full_date: date | None
    horizons: tuple[HorizonProjection, ...]
    status_label: str
    disclaimer: str = FORECAST_DISCLAIMER


def _build_horizons(
    used_gb: float,
    total_gb: float,
    avg_daily_growth: float | None,
    horizons: tuple[int, ...] = FORECAST_HORIZONS,
) -> tuple[HorizonProjection, ...]:
    """Compute projected usage and utilization at each requested day horizon."""
    rate = avg_daily_growth if (avg_daily_growth is not None and avg_daily_growth > 0.0) else 0.0
    results: list[HorizonProjection] = []
    for days in horizons:
        raw_projected = used_gb + (rate * days)
        exceeds = raw_projected >= total_gb
        clamped = min(total_gb, max(0.0, raw_projected))
        pct = (clamped / total_gb) * 100.0 if total_gb > 0 else 0.0
        results.append(
            HorizonProjection(
                horizon_days=days,
                projected_used_gb=clamped,
                projected_utilization_pct=pct,
                exceeds_capacity=exceeds,
            )
        )
    return tuple(results)


def forecast_host_capacity(host: str, snapshots: Sequence[Snapshot]) -> CapacityForecast:
    """Forecast capacity exhaustion using total positive storage growth over observed transitions.

    Formulas:
        Average Daily Growth = Total positive storage growth / Observed day span
        Estimated Days Until Full = Remaining Capacity / Average Daily Growth  (when growth > 0)
    """
    latest = snapshots[-1]
    remaining = max(0.0, latest.free_gb)
    transitions = max(0, len(snapshots) - 1)

    if transitions == 0:
        avg_growth: float | None = None
        positive_total = 0.0
    else:
        positive_total = sum(
            max(0.0, snapshots[idx].used_gb - snapshots[idx - 1].used_gb)
            for idx in range(1, len(snapshots))
        )
        observed_days = (latest.date - snapshots[0].date).days
        divisor = observed_days if observed_days > 0 else transitions
        avg_growth = positive_total / divisor

    if remaining <= 0.0:
        days_to_full: float | None = 0.0
        est_date: date | None = latest.date
        status = "Estimate: Already Full"
    elif avg_growth is None:
        days_to_full = None
        est_date = None
        status = "Insufficient History (need >= 2 snapshots)"
    elif avg_growth <= 0.0:
        days_to_full = math.inf
        est_date = None
        status = "Estimate: Stable (no positive growth)"
    else:
        days_to_full = remaining / avg_growth
        est_date = (
            latest.date + timedelta(days=math.ceil(days_to_full))
            if days_to_full <= MAX_CALENDAR_HORIZON_DAYS
            else None
        )
        status = "Estimate: Positive Growth"

    return CapacityForecast(
        host=host,
        as_of_date=latest.date,
        total_capacity_gb=latest.total_gb,
        used_capacity_gb=latest.used_gb,
        remaining_capacity_gb=remaining,
        current_utilization_pct=latest.utilization_pct,
        positive_growth_total_gb=positive_total,
        observed_transitions=transitions,
        average_daily_growth_gb=avg_growth,
        estimated_days_to_full=days_to_full,
        estimated_full_date=est_date,
        horizons=_build_horizons(latest.used_gb, latest.total_gb, avg_growth),
        status_label=status,
    )


def forecast_fleet(
    snapshots_by_host: Mapping[str, Sequence[Snapshot]],
) -> list[CapacityForecast]:
    """Build capacity forecasts for all hosts in deterministic alphabetical order."""
    return [
        forecast_host_capacity(host, snapshots_by_host[host])
        for host in sorted(snapshots_by_host)
        if snapshots_by_host[host]
    ]

