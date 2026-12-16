"""Tests for explainable alerts, Z-score anomaly detection, forecasting, what-if, and live demo."""

from __future__ import annotations

import math
from datetime import date

import pytest

from disk_monitor.analytics import (
    compute_moving_mean_std,
    compute_z_score,
    detect_host_growth_anomalies,
)
from disk_monitor.explanations import explain_alert, format_alert_explanation_text
from disk_monitor.forecasting import forecast_host_capacity
from disk_monitor.models import (
    Alert,
    InputValidationError,
    Rule,
    RuleType,
    Severity,
    Snapshot,
    TriggerMode,
)
from disk_monitor.simulation import DemoScenario, LiveDemoSimulator, run_what_if_simulation


def _snap(day: int, host: str, used: float, total: float = 1000.0, inode: float = 30.0) -> Snapshot:
    return Snapshot(
        date=date(2026, 12, day),
        host=host,
        used_gb=used,
        total_gb=total,
        inode_pct=inode,
    )


# --- Feature 1: Explainable Alerts ---
@pytest.mark.parametrize(
    ("rule_type", "value", "threshold", "expected_title"),
    [
        (RuleType.UTILIZATION_PCT, 91.0, 85.0, "High Disk Utilization"),
        (RuleType.DAILY_GROWTH_GB, 120.0, 80.0, "Rapid Daily Storage Growth"),
        (RuleType.DAYS_TO_FULL, 3.0, 7.0, "Low Capacity Runway (Days to Full)"),
        (RuleType.INODE_DIVERGENCE, 45.0, 30.0, "High Inode vs Disk Divergence"),
    ],
)
def test_alert_explanation_covers_all_rule_types(
    rule_type: RuleType,
    value: float,
    threshold: float,
    expected_title: str,
) -> None:
    alert = Alert(
        date=date(2026, 12, 5),
        rule_id="test-rule",
        host="web-01",
        rule_type=rule_type,
        metric_value=value,
        threshold=threshold,
        message="msg",
        severity=Severity.CRITICAL,
    )
    rule = Rule(
        id="test-rule",
        type=rule_type,
        threshold=threshold,
        mode=TriggerMode.HYSTERESIS,
        recovery_threshold=threshold - 5.0 if rule_type is not RuleType.DAYS_TO_FULL else threshold + 5.0,
        streak_days=2,
        severity=Severity.CRITICAL,
    )

    exp = explain_alert(alert, rule)
    text = format_alert_explanation_text(exp)

    assert exp.title == expected_title
    assert exp.server == "web-01"
    assert "web-01" in text
    assert "Observed value:" in text
    assert "Configured threshold:" in text
    assert "What happened:" in text
    assert "Why it triggered:" in text
    assert "Suggested action:" in text
    assert "2 consecutive" in exp.why_triggered
    assert "hysteresis" in exp.why_triggered


# --- Feature 2: Statistical Z-Score Anomaly Detection ---
def test_z_score_calculation_and_anomaly_flagging() -> None:
    mean, std = compute_moving_mean_std([10.0, 12.0, 8.0])
    assert mean == pytest.approx(10.0)
    assert std == pytest.approx(math.sqrt(8.0 / 3.0))
    z = compute_z_score(20.0, mean, std)
    assert z is not None and z > 2.0

    # Baseline transitions: +10, +12, +8 (mean=10, std~1.633), then spike +25 (Z~9.18 > 2.0)
    snaps = [
        _snap(1, "web-01", used=100.0),
        _snap(2, "web-01", used=110.0),
        _snap(3, "web-01", used=122.0),
        _snap(4, "web-01", used=130.0),
        _snap(5, "web-01", used=155.0),
    ]
    res = detect_host_growth_anomalies("web-01", snaps, z_threshold=2.0)

    assert res.status == "Anomalies Detected"
    assert len(res.anomalies) == 1
    anom = res.anomalies[0]
    assert anom.date == date(2026, 12, 5)
    assert anom.actual_growth_gb == pytest.approx(25.0)
    assert anom.historical_mean_gb == pytest.approx(10.0)
    assert anom.z_score > 2.0
    assert "Z-score" in anom.reason


def test_anomaly_detection_insufficient_historical_data() -> None:
    snaps = [_snap(1, "tiny-01", used=10.0), _snap(2, "tiny-01", used=20.0)]
    res = detect_host_growth_anomalies("tiny-01", snaps)

    assert res.status == "Insufficient Data"
    assert res.anomalies == ()
    assert "Need at least" in res.note


def test_anomaly_detection_zero_standard_deviation_safe() -> None:
    assert compute_z_score(50.0, 10.0, 0.0) is None

    # Baseline growths are strictly +10, +10, +10 (std == 0)
    snaps = [
        _snap(1, "flat-01", used=100.0),
        _snap(2, "flat-01", used=110.0),
        _snap(3, "flat-01", used=120.0),
        _snap(4, "flat-01", used=130.0),
        _snap(5, "flat-01", used=180.0),
    ]
    res = detect_host_growth_anomalies("flat-01", snaps)

    assert res.status == "Normal (Zero Variance)"
    assert res.anomalies == ()
    assert "zero standard deviation" in res.note.lower()


# --- Feature 3: Predictive Capacity Forecasting ---
def test_capacity_forecasting_positive_growth_and_horizons() -> None:
    # Transitions: +10, -5 (ignored in positive sum), +20 => positive total = 30 over 3 days => avg = 10 GB/day
    # Remaining = 1000 - 700 = 300 GB => Est days to full = 30 days
    snaps = [
        _snap(1, "db-01", used=675.0, total=1000.0),
        _snap(2, "db-01", used=685.0, total=1000.0),
        _snap(3, "db-01", used=680.0, total=1000.0),
        _snap(4, "db-01", used=700.0, total=1000.0),
    ]
    fc = forecast_host_capacity("db-01", snaps)

    assert fc.positive_growth_total_gb == pytest.approx(30.0)
    assert fc.average_daily_growth_gb == pytest.approx(10.0)
    assert fc.remaining_capacity_gb == pytest.approx(300.0)
    assert fc.estimated_days_to_full == pytest.approx(30.0)
    assert fc.estimated_full_date == date(2027, 1, 3)

    horizons = {h.horizon_days: h for h in fc.horizons}
    assert horizons[7].projected_used_gb == pytest.approx(770.0)
    assert horizons[15].projected_used_gb == pytest.approx(850.0)
    assert horizons[30].projected_used_gb == pytest.approx(1000.0)
    assert horizons[30].exceeds_capacity is True


def test_capacity_forecasting_zero_and_negative_growth() -> None:
    snaps = [
        _snap(1, "clean-01", used=500.0, total=1000.0),
        _snap(2, "clean-01", used=500.0, total=1000.0),
        _snap(3, "clean-01", used=450.0, total=1000.0),
    ]
    fc = forecast_host_capacity("clean-01", snaps)

    assert fc.average_daily_growth_gb == 0.0
    assert fc.estimated_days_to_full is not None and math.isinf(fc.estimated_days_to_full)
    assert fc.estimated_full_date is None
    assert all(h.projected_used_gb == pytest.approx(450.0) for h in fc.horizons)


# --- Feature 4: What-If Simulation ---
def test_what_if_simulation_calculations_and_validation() -> None:
    res = run_what_if_simulation(
        original_used_gb=800.0,
        original_total_gb=1000.0,
        original_daily_growth_gb=10.0,
        simulated_daily_growth_gb=20.0,
    )

    assert res.original_remaining_gb == pytest.approx(200.0)
    assert res.original_days_to_full == pytest.approx(20.0)
    assert res.simulated_days_to_full == pytest.approx(10.0)
    assert res.delta_days == pytest.approx(-10.0)

    res_extra = run_what_if_simulation(800.0, 1000.0, 10.0, growth_increase_gb=10.0)
    assert res_extra.simulated_days_to_full == pytest.approx(10.0)

    with pytest.raises(InputValidationError):
        run_what_if_simulation(1200.0, 1000.0, 10.0)


# --- Feature 5: Live Demo Simulator ---
def test_live_demo_simulator_scenarios_and_controls() -> None:
    sim = LiveDemoSimulator(scenario=DemoScenario.SUDDEN_GROWTH)
    assert len(sim.snapshots_by_host) == 6
    assert all(host.startswith("sim-") for host in sim.snapshots_by_host)

    sim.step()
    bundle = sim.evaluate(z_threshold=2.0)
    assert bundle.fleet.total_servers == 6
    assert len(bundle.alerts) >= 1
    assert len(bundle.anomalies) >= 1

    sim.reset(DemoScenario.HIGH_INODES)
    assert sim.step_count == 0
    sim.step()
    sim.step()
    sim.step()
    inode_bundle = sim.evaluate()
    assert any(a.rule_type is RuleType.INODE_DIVERGENCE for a in inode_bundle.alerts)

    sim.reset(DemoScenario.RECOVERY)
    sim.step()
    rec_bundle = sim.evaluate()
    assert rec_bundle.fleet.total_servers == 6

