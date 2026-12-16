"""Tests for rule evaluation metrics, state transitions, and deterministic sorting."""

from __future__ import annotations

from datetime import date

from disk_monitor.evaluator import evaluate_rules
from disk_monitor.models import Rule, RuleType, Snapshot, TriggerMode


def _snap(day: int, host: str, used: float, total: float = 100.0, inode: float = 20.0) -> Snapshot:
    return Snapshot(
        date=date(2026, 12, day),
        host=host,
        used_gb=used,
        total_gb=total,
        inode_pct=inode,
    )


def test_utilization_pct_and_inode_divergence() -> None:
    snaps = {
        "db-01": [
            _snap(1, "db-01", used=50.0, total=100.0, inode=85.0),  # div = 35%
            _snap(2, "db-01", used=85.0, total=100.0, inode=90.0),  # util = 85%, div = 5%
        ]
    }
    rules = [
        Rule(id="util-85", type=RuleType.UTILIZATION_PCT, threshold=85.0),
        Rule(id="inode-div", type=RuleType.INODE_DIVERGENCE, threshold=25.0),
    ]

    alerts = evaluate_rules(snaps, rules)

    assert [(a.date, a.rule_id, a.host) for a in alerts] == [
        (date(2026, 12, 1), "inode-div", "db-01"),
        (date(2026, 12, 2), "util-85", "db-01"),
    ]


def test_daily_growth_gb_normalizes_multiday_gaps() -> None:
    snaps = {
        "app-01": [
            _snap(1, "app-01", used=10.0),
            _snap(4, "app-01", used=40.0),  # +30 GB over 3 days = 10 GB/day
            _snap(5, "app-01", used=45.0),  # +5 GB over 1 day = 5 GB/day
        ]
    }
    rules = [Rule(id="growth-10", type=RuleType.DAILY_GROWTH_GB, threshold=10.0)]

    alerts = evaluate_rules(snaps, rules)

    assert len(alerts) == 1
    assert alerts[0].date == date(2026, 12, 4)
    assert alerts[0].metric_value == 10.0


def test_days_to_full_handles_growth_shrinkage_and_already_full() -> None:
    snaps = {
        "cache-01": [
            _snap(1, "cache-01", used=50.0, total=100.0),  # no prior day
            _snap(2, "cache-01", used=75.0, total=100.0),  # +25/day, 25 free => 1.0 day
            _snap(3, "cache-01", used=60.0, total=100.0),  # shrinking => inf, no alert
            _snap(4, "cache-01", used=60.0, total=100.0),  # flat => inf, no alert
        ],
        "full-01": [
            _snap(1, "full-01", used=100.0, total=100.0),  # already full on day 1 => 0.0 days
        ],
    }
    rules = [Rule(id="runway-3d", type=RuleType.DAYS_TO_FULL, threshold=3.0)]

    alerts = evaluate_rules(snaps, rules)

    assert [(a.date, a.host, a.metric_value) for a in alerts] == [
        (date(2026, 12, 1), "full-01", 0.0),
        (date(2026, 12, 2), "cache-01", 1.0),
    ]


def test_first_trigger_suppresses_consecutive_breaches_and_resets_per_host() -> None:
    snaps = {
        "web-01": [
            _snap(1, "web-01", used=85.0),  # triggers
            _snap(2, "web-01", used=90.0),  # suppressed
            _snap(3, "web-01", used=70.0),  # recovers
            _snap(4, "web-01", used=82.0),  # triggers again
        ],
        "web-02": [
            _snap(1, "web-02", used=88.0),  # independent host triggers on day 1
        ],
    }
    rules = [
        Rule(
            id="util-first",
            type=RuleType.UTILIZATION_PCT,
            threshold=80.0,
            mode=TriggerMode.FIRST_TRIGGER,
        )
    ]

    alerts = evaluate_rules(snaps, rules)

    assert [(a.date, a.host) for a in alerts] == [
        (date(2026, 12, 1), "web-01"),
        (date(2026, 12, 1), "web-02"),
        (date(2026, 12, 4), "web-01"),
    ]


def test_hysteresis_upper_bound_utilization() -> None:
    snaps = {
        "node-a": [
            _snap(1, "node-a", used=85.0),  # >= 80 -> fire
            _snap(2, "node-a", used=75.0),  # > 70 -> stay active (suppressed)
            _snap(3, "node-a", used=85.0),  # still active -> suppressed
            _snap(4, "node-a", used=70.0),  # <= 70 -> recover
            _snap(5, "node-a", used=82.0),  # >= 80 -> fire again
        ],
    }
    rules = [
        Rule(
            id="hyst-util",
            type=RuleType.UTILIZATION_PCT,
            threshold=80.0,
            mode=TriggerMode.HYSTERESIS,
            recovery_threshold=70.0,
        ),
    ]

    alerts = evaluate_rules(snaps, rules)

    assert [(a.date, a.rule_id, a.host) for a in alerts] == [
        (date(2026, 12, 1), "hyst-util", "node-a"),
        (date(2026, 12, 5), "hyst-util", "node-a"),
    ]


def test_hysteresis_lower_bound_days_to_full() -> None:
    snaps = {
        "node-b": [
            _snap(1, "node-b", used=50.0, total=100.0),
            _snap(2, "node-b", used=80.0, total=100.0),  # +30/d, 20 free => 0.67d <= 3 -> fire
            _snap(3, "node-b", used=82.0, total=100.0),  # +2/d, 18 free => 9d (< 10 rec) -> active
            _snap(4, "node-b", used=84.0, total=100.0),  # +2/d, 16 free => 8d <= 10 -> suppressed
            _snap(5, "node-b", used=80.0, total=100.0),  # -4/d => inf >= 10 -> recover
            _snap(6, "node-b", used=95.0, total=100.0),  # +15/d, 5 free => 0.33d <= 3 -> fire
        ],
    }
    rules = [
        Rule(
            id="hyst-ttf",
            type=RuleType.DAYS_TO_FULL,
            threshold=3.0,
            mode=TriggerMode.HYSTERESIS,
            recovery_threshold=10.0,
        ),
    ]

    alerts = evaluate_rules(snaps, rules)

    assert [(a.date, a.rule_id, a.host) for a in alerts] == [
        (date(2026, 12, 2), "hyst-ttf", "node-b"),
        (date(2026, 12, 6), "hyst-ttf", "node-b"),
    ]


def test_disabled_rules_are_skipped_and_output_is_sorted_by_date_then_rule_id() -> None:
    snaps = {
        "z-host": [_snap(2, "z-host", used=95.0)],
        "a-host": [_snap(1, "a-host", used=95.0), _snap(2, "a-host", used=95.0)],
    }
    rules = [
        Rule(id="rule-b", type=RuleType.UTILIZATION_PCT, threshold=90.0),
        Rule(id="rule-a", type=RuleType.UTILIZATION_PCT, threshold=80.0),
        Rule(id="rule-disabled", type=RuleType.UTILIZATION_PCT, threshold=10.0, enabled=False),
    ]

    alerts = evaluate_rules(snaps, rules)

    assert [(a.date, a.rule_id, a.host) for a in alerts] == [
        (date(2026, 12, 1), "rule-a", "a-host"),
        (date(2026, 12, 1), "rule-b", "a-host"),
        (date(2026, 12, 2), "rule-a", "a-host"),
        (date(2026, 12, 2), "rule-a", "z-host"),
        (date(2026, 12, 2), "rule-b", "a-host"),
        (date(2026, 12, 2), "rule-b", "z-host"),
    ]
