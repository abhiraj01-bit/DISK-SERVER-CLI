"""Tests for analytics, forecasting, streak detection, rule saving, and report exports."""

from __future__ import annotations

import json
import math
from datetime import date
from pathlib import Path

import pytest

from disk_monitor.analytics import build_analytics_bundle
from disk_monitor.evaluator import evaluate_rules
from disk_monitor.models import (
    HealthStatus,
    HealthThresholds,
    InputValidationError,
    Rule,
    RuleType,
    Severity,
    Snapshot,
    TriggerMode,
)
from disk_monitor.report_generator import export_report
from disk_monitor.rules_loader import load_rules, save_rules


def _snap(day: int, host: str, used: float, total: float = 100.0, inode: float = 20.0) -> Snapshot:
    return Snapshot(
        date=date(2026, 12, day),
        host=host,
        used_gb=used,
        total_gb=total,
        inode_pct=inode,
    )


def test_streak_detection_requires_consecutive_breaches() -> None:
    snaps = {
        "app-01": [
            _snap(1, "app-01", used=10.0),
            _snap(2, "app-01", used=25.0),  # +15/d (streak 1)
            _snap(3, "app-01", used=28.0),  # +3/d (streak resets to 0)
            _snap(4, "app-01", used=40.0),  # +12/d (streak 1)
            _snap(5, "app-01", used=55.0),  # +15/d (streak 2 -> triggers)
            _snap(6, "app-01", used=70.0),  # +15/d (streak 3 -> suppressed by first_trigger)
        ]
    }
    rules = [
        Rule(
            id="growth-streak",
            type=RuleType.DAILY_GROWTH_GB,
            threshold=10.0,
            mode=TriggerMode.FIRST_TRIGGER,
            streak_days=2,
            severity=Severity.CRITICAL,
        )
    ]

    alerts = evaluate_rules(snaps, rules)

    assert len(alerts) == 1
    assert alerts[0].date == date(2026, 12, 5)
    assert alerts[0].severity is Severity.CRITICAL


def test_analytics_bundle_fleet_health_and_forecasting_edge_cases() -> None:
    snaps = {
        "healthy-01": [
            _snap(1, "healthy-01", used=20.0, total=100.0),
            _snap(3, "healthy-01", used=18.0, total=100.0),  # shrinking -> inf days
        ],
        "warn-01": [
            _snap(1, "warn-01", used=77.0, total=100.0),
            _snap(2, "warn-01", used=78.0, total=100.0),  # +1/d => 22d left, 78% util >= 75% -> Warning
        ],
        "crit-01": [
            _snap(1, "crit-01", used=100.0, total=100.0),  # single snapshot, already full -> 0d -> Critical
        ],
        "single-01": [
            _snap(1, "single-01", used=40.0, total=100.0),  # single snapshot, unknown growth -> None
        ],
    }
    rules = [Rule(id="u90", type=RuleType.UTILIZATION_PCT, threshold=90.0, severity=Severity.CRITICAL)]

    bundle = build_analytics_bundle(snaps, rules)

    assert bundle.fleet.total_servers == 4
    assert bundle.fleet.healthy_servers == 2
    assert bundle.fleet.warning_servers == 1
    assert bundle.fleet.critical_servers == 1
    assert bundle.fleet.active_alerts == 1

    by_host = {h.host: h for h in bundle.hosts}
    assert by_host["healthy-01"].health is HealthStatus.HEALTHY
    assert math.isinf(by_host["healthy-01"].estimated_days_to_full or 0.0)
    assert by_host["healthy-01"].predicted_full_date is None

    assert by_host["warn-01"].health is HealthStatus.WARNING
    assert by_host["crit-01"].health is HealthStatus.CRITICAL
    assert by_host["crit-01"].estimated_days_to_full == 0.0
    assert by_host["single-01"].estimated_days_to_full is None


def test_analytics_bundle_handles_empty_dataset() -> None:
    bundle = build_analytics_bundle({}, [], HealthThresholds())
    assert bundle.fleet.total_servers == 0
    assert bundle.fleet.average_utilization_pct == 0.0
    assert bundle.alerts == []
    assert bundle.hosts == []


def test_save_rules_preserves_wrapper_format_and_validates_fields(tmp_path: Path) -> None:
    wrapped_file = tmp_path / "rules.json"
    wrapped_file.write_text(
        json.dumps({"rules": [{"id": "r1", "type": "utilization_pct", "threshold": 80}]}),
        encoding="utf-8",
    )

    rules = load_rules(wrapped_file)
    updated = [
        Rule(
            id=rules[0].id,
            type=rules[0].type,
            threshold=85.0,
            mode=TriggerMode.HYSTERESIS,
            recovery_threshold=75.0,
            streak_days=2,
            severity=Severity.CRITICAL,
            description="Updated",
        )
    ]
    save_rules(wrapped_file, updated)

    raw_saved = json.loads(wrapped_file.read_text(encoding="utf-8"))
    assert isinstance(raw_saved, dict)
    assert "rules" in raw_saved
    reloaded = load_rules(wrapped_file)
    assert reloaded == updated

    bad_streak = tmp_path / "bad_streak.json"
    bad_streak.write_text(
        json.dumps([{"id": "r1", "type": "utilization_pct", "threshold": 80, "streak_days": 0}]),
        encoding="utf-8",
    )
    with pytest.raises(InputValidationError, match=">= 1"):
        load_rules(bad_streak)


@pytest.mark.parametrize("kind", ["alerts", "servers", "analytics", "forecasts", "full"])
def test_export_report_csv_json_and_pdf(tmp_path: Path, kind: str) -> None:
    snaps = {
        "web-01": [
            _snap(1, "web-01", used=70.0, total=100.0, inode=40.0),
            _snap(2, "web-01", used=85.0, total=100.0, inode=45.0),
        ]
    }
    rules = [Rule(id="u80", type=RuleType.UTILIZATION_PCT, threshold=80.0)]
    bundle = build_analytics_bundle(snaps, rules)

    json_out = export_report(tmp_path / f"{kind}.json", kind, "json", bundle, snaps)
    csv_out = export_report(tmp_path / f"{kind}.csv", kind, "csv", bundle, snaps)
    pdf_out = export_report(tmp_path / f"{kind}.pdf", kind, "pdf", bundle, snaps)

    assert json_out.exists() and json.loads(json_out.read_text(encoding="utf-8"))
    assert csv_out.exists() and csv_out.read_text(encoding="utf-8").strip()
    assert pdf_out.exists() and pdf_out.read_bytes().startswith(b"%PDF")

