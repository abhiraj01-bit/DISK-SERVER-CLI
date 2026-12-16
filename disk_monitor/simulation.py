"""What-if capacity simulation and live demo telemetry generator (in-memory only)."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from enum import StrEnum

from disk_monitor.analytics import AnalyticsBundle, DEFAULT_ANOMALY_Z_THRESHOLD, build_analytics_bundle
from disk_monitor.models import (
    InputValidationError,
    Rule,
    RuleType,
    Severity,
    Snapshot,
    TriggerMode,
)


class DemoScenario(StrEnum):
    """Selectable demonstration scenarios for interview and walkthrough mode."""

    NORMAL = "Normal Operation"
    SUDDEN_GROWTH = "Sudden Disk Growth"
    APPROACHING_FULL = "Approaching Full Capacity"
    HIGH_INODES = "High Inode Utilization"
    RECOVERY = "Recovery After Cleanup"


@dataclass(frozen=True, slots=True)
class WhatIfResult:
    """Comparison of original vs simulated capacity exhaustion estimates."""

    original_used_gb: float
    original_total_gb: float
    original_daily_growth_gb: float
    original_remaining_gb: float
    original_utilization_pct: float
    original_days_to_full: float | None
    simulated_used_gb: float
    simulated_total_gb: float
    simulated_daily_growth_gb: float
    simulated_remaining_gb: float
    simulated_utilization_pct: float
    simulated_days_to_full: float | None
    delta_days: float | None
    note: str = "SIMULATED WHAT-IF CALCULATION (original CSV and JSON rules unchanged)."


def _estimate_days(used_gb: float, total_gb: float, daily_growth_gb: float) -> float:
    """Estimate days until full capacity from current used, total, and daily growth."""
    remaining = total_gb - used_gb
    if remaining <= 0.0:
        return 0.0
    if daily_growth_gb <= 0.0:
        return math.inf
    return remaining / daily_growth_gb


def _validate_capacity_inputs(used_gb: float, total_gb: float, growth_gb: float, label: str) -> None:
    for val, name in ((used_gb, "used_gb"), (total_gb, "total_gb"), (growth_gb, "daily_growth_gb")):
        if not math.isfinite(val):
            raise InputValidationError(f"{label} {name} must be a finite number.")
    if total_gb <= 0.0:
        raise InputValidationError(f"{label} total capacity must be > 0 GB.")
    if used_gb < 0.0:
        raise InputValidationError(f"{label} used storage must be >= 0 GB.")
    if used_gb > total_gb:
        raise InputValidationError(
            f"{label} used storage ({used_gb:.2f} GB) cannot exceed total capacity ({total_gb:.2f} GB)."
        )


def run_what_if_simulation(
    original_used_gb: float,
    original_total_gb: float,
    original_daily_growth_gb: float,
    *,
    simulated_used_gb: float | None = None,
    simulated_total_gb: float | None = None,
    simulated_daily_growth_gb: float | None = None,
    growth_increase_gb: float = 0.0,
) -> WhatIfResult:
    """Compute temporary what-if capacity impact without touching any files."""
    _validate_capacity_inputs(original_used_gb, original_total_gb, original_daily_growth_gb, "Original")
    if not math.isfinite(growth_increase_gb):
        raise InputValidationError("Growth increase must be a finite number.")

    sim_used = original_used_gb if simulated_used_gb is None else simulated_used_gb
    sim_total = original_total_gb if simulated_total_gb is None else simulated_total_gb
    base_sim_growth = (
        original_daily_growth_gb if simulated_daily_growth_gb is None else simulated_daily_growth_gb
    )
    sim_growth = base_sim_growth + growth_increase_gb
    _validate_capacity_inputs(sim_used, sim_total, sim_growth, "Simulated")

    orig_rem = max(0.0, original_total_gb - original_used_gb)
    sim_rem = max(0.0, sim_total - sim_used)
    orig_days = _estimate_days(original_used_gb, original_total_gb, original_daily_growth_gb)
    sim_days = _estimate_days(sim_used, sim_total, sim_growth)

    delta: float | None = None
    if math.isfinite(orig_days) and math.isfinite(sim_days):
        delta = sim_days - orig_days

    return WhatIfResult(
        original_used_gb=original_used_gb,
        original_total_gb=original_total_gb,
        original_daily_growth_gb=original_daily_growth_gb,
        original_remaining_gb=orig_rem,
        original_utilization_pct=(original_used_gb / original_total_gb) * 100.0,
        original_days_to_full=orig_days,
        simulated_used_gb=sim_used,
        simulated_total_gb=sim_total,
        simulated_daily_growth_gb=sim_growth,
        simulated_remaining_gb=sim_rem,
        simulated_utilization_pct=(sim_used / sim_total) * 100.0,
        simulated_days_to_full=sim_days,
        delta_days=delta,
    )


def default_demo_rules() -> list[Rule]:
    """Default rules used by Live Demo Mode when no custom rules are supplied."""
    return [
        Rule(
            id="demo-util-warn",
            type=RuleType.UTILIZATION_PCT,
            threshold=80.0,
            mode=TriggerMode.HYSTERESIS,
            recovery_threshold=74.0,
            severity=Severity.WARNING,
            description="Simulated disk utilization warning with hysteresis",
        ),
        Rule(
            id="demo-util-crit",
            type=RuleType.UTILIZATION_PCT,
            threshold=90.0,
            mode=TriggerMode.FIRST_TRIGGER,
            severity=Severity.CRITICAL,
            description="Simulated critical disk capacity threshold",
        ),
        Rule(
            id="demo-growth-spike",
            type=RuleType.DAILY_GROWTH_GB,
            threshold=50.0,
            mode=TriggerMode.ALWAYS,
            severity=Severity.WARNING,
            description="Simulated rapid daily storage growth",
        ),
        Rule(
            id="demo-runway-crit",
            type=RuleType.DAYS_TO_FULL,
            threshold=7.0,
            mode=TriggerMode.ALWAYS,
            severity=Severity.CRITICAL,
            description="Simulated low days-to-full runway",
        ),
        Rule(
            id="demo-inode-skew",
            type=RuleType.INODE_DIVERGENCE,
            threshold=35.0,
            mode=TriggerMode.FIRST_TRIGGER,
            severity=Severity.WARNING,
            description="Simulated inode exhaustion outpacing block usage",
        ),
    ]


@dataclass(frozen=True, slots=True)
class _SimServerSeed:
    host: str
    total_gb: float
    start_used_gb: float
    base_growth_gb: float
    start_inode_pct: float
    base_inode_step: float


_SIM_FLEET: tuple[_SimServerSeed, ...] = (
    _SimServerSeed("sim-web-01", 1000.0, 460.0, 8.0, 38.0, 0.6),
    _SimServerSeed("sim-web-02", 1000.0, 620.0, 10.0, 44.0, 0.5),
    _SimServerSeed("sim-db-01", 2000.0, 1180.0, 15.0, 41.0, 0.4),
    _SimServerSeed("sim-db-02", 2000.0, 920.0, 12.0, 35.0, 0.4),
    _SimServerSeed("sim-cache-01", 500.0, 160.0, 3.0, 52.0, 1.0),
    _SimServerSeed("sim-archive-01", 4000.0, 1400.0, 18.0, 22.0, 0.2),
)


class LiveDemoSimulator:
    """In-memory fleet simulator for demonstrating monitoring, anomalies, and forecasts."""

    def __init__(
        self,
        scenario: DemoScenario = DemoScenario.NORMAL,
        rules: Sequence[Rule] | None = None,
        start_date: date = date(2026, 12, 1),
    ) -> None:
        self.start_date = start_date
        self.rules: list[Rule] = list(rules) if rules is not None else default_demo_rules()
        self.scenario: DemoScenario = scenario
        self.step_count: int = 0
        self.current_date: date = start_date
        self.snapshots_by_host: dict[str, list[Snapshot]] = {}
        self.reset(scenario)

    def set_scenario(self, scenario: DemoScenario) -> None:
        """Switch active simulation scenario without discarding existing history."""
        self.scenario = scenario

    def reset(self, scenario: DemoScenario | None = None) -> None:
        """Reset simulated fleet to 5 baseline historical days."""
        if scenario is not None:
            self.scenario = scenario
        self.step_count = 0
        self.snapshots_by_host = {}

        baseline_days = 5
        for seed in _SIM_FLEET:
            snaps: list[Snapshot] = []
            used = seed.start_used_gb
            inode = seed.start_inode_pct
            if self.scenario is DemoScenario.RECOVERY and seed.host in ("sim-db-01", "sim-web-02"):
                used = seed.total_gb * 0.86
            elif self.scenario is DemoScenario.APPROACHING_FULL and seed.host in ("sim-db-01", "sim-web-02"):
                used = seed.total_gb * 0.78

            for day_idx in range(baseline_days):
                snap_date = self.start_date + timedelta(days=day_idx)
                if day_idx > 0:
                    # Slight deterministic jitter keeps std > 0 so Z-score stays well-defined.
                    jitter = ((day_idx % 3) - 1) * 0.8
                    used = min(seed.total_gb, max(0.0, used + seed.base_growth_gb + jitter))
                    inode = min(100.0, max(0.0, inode + seed.base_inode_step))
                snaps.append(
                    Snapshot(
                        date=snap_date,
                        host=seed.host,
                        used_gb=round(used, 2),
                        total_gb=seed.total_gb,
                        inode_pct=round(inode, 2),
                    )
                )
            self.snapshots_by_host[seed.host] = snaps

        self.current_date = self.start_date + timedelta(days=baseline_days - 1)

    def _next_deltas(self, seed: _SimServerSeed, step_num: int) -> tuple[float, float]:
        """Return (delta_used_gb, delta_inode_pct) for the selected scenario."""
        jitter = ((step_num + len(seed.host)) % 3 - 1) * 0.6
        dg = seed.base_growth_gb + jitter
        di = seed.base_inode_step

        if self.scenario is DemoScenario.SUDDEN_GROWTH:
            if seed.host == "sim-web-01":
                dg = 120.0 + (step_num * 8.0)
                di = 2.5
            elif seed.host == "sim-db-01":
                dg = 95.0
                di = 1.5
        elif self.scenario is DemoScenario.APPROACHING_FULL:
            if seed.host in ("sim-db-01", "sim-web-02"):
                dg = seed.total_gb * 0.045
                di = 1.8
        elif self.scenario is DemoScenario.HIGH_INODES:
            if seed.host in ("sim-cache-01", "sim-web-01"):
                dg = 2.0
                di = 9.5
        elif self.scenario is DemoScenario.RECOVERY:
            if seed.host in ("sim-db-01", "sim-web-02"):
                if step_num <= 2:
                    dg = -seed.total_gb * 0.14
                    di = -7.0
                else:
                    dg = 3.0
                    di = 0.2
        return dg, di

    def step(self) -> dict[str, list[Snapshot]]:
        """Advance the simulated fleet by 1 day and append new readings."""
        self.step_count += 1
        self.current_date = self.current_date + timedelta(days=1)

        for seed in _SIM_FLEET:
            history = self.snapshots_by_host[seed.host]
            prev = history[-1]
            dg, di = self._next_deltas(seed, self.step_count)
            next_used = min(seed.total_gb, max(0.0, prev.used_gb + dg))
            next_inode = min(100.0, max(0.0, prev.inode_pct + di))
            history.append(
                Snapshot(
                    date=self.current_date,
                    host=seed.host,
                    used_gb=round(next_used, 2),
                    total_gb=seed.total_gb,
                    inode_pct=round(next_inode, 2),
                )
            )
        return self.snapshots_by_host

    def evaluate(self, *, z_threshold: float = DEFAULT_ANOMALY_Z_THRESHOLD) -> AnalyticsBundle:
        """Evaluate current simulated snapshots through the shared analytics backend."""
        return build_analytics_bundle(
            self.snapshots_by_host,
            self.rules,
            z_threshold=z_threshold,
        )

