"""Tests for JSON rules loading and schema validation."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from disk_monitor.models import InputValidationError, RuleType, TriggerMode
from disk_monitor.rules_loader import load_rules


def _write_json(tmp_path: Path, payload: object) -> Path:
    path = tmp_path / "rules.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def test_load_rules_accepts_list_and_wrapped_object(tmp_path: Path) -> None:
    rules_payload = [
        {"id": "r1", "type": "utilization_pct", "threshold": 85},
        {
            "id": "r2",
            "type": "days_to_full",
            "threshold": 7,
            "mode": "hysteresis",
            "recovery_threshold": 14,
            "enabled": False,
            "description": "Low runway",
        },
    ]

    from_list = load_rules(_write_json(tmp_path, rules_payload))
    from_obj = load_rules(_write_json(tmp_path, {"rules": rules_payload}))

    assert from_list == from_obj
    assert len(from_list) == 2
    assert from_list[0].type is RuleType.UTILIZATION_PCT
    assert from_list[0].mode is TriggerMode.ALWAYS
    assert from_list[1].type is RuleType.DAYS_TO_FULL
    assert from_list[1].mode is TriggerMode.HYSTERESIS
    assert from_list[1].recovery_threshold == 14.0
    assert from_list[1].enabled is False
    assert from_list[1].description == "Low runway"


@pytest.mark.parametrize(
    ("payload", "expected_fragment"),
    [
        ({"other": []}, "unexpected key"),
        ({"rules": "not-a-list"}, "rules"),
        (["not-an-object"], "JSON object"),
        ([{"id": "r1", "type": "utilization_pct"}], "missing required"),
        ([{"id": "r1", "type": "utilization_pct", "threshold": 80, "extra": 1}], "unknown field"),
        ([{"id": " ", "type": "utilization_pct", "threshold": 80}], "non-empty string"),
        (
            [
                {"id": "dup", "type": "utilization_pct", "threshold": 80},
                {"id": "dup", "type": "daily_growth_gb", "threshold": 5},
            ],
            "Duplicate rule id",
        ),
        ([{"id": "r1", "type": "unknown", "threshold": 80}], "invalid 'type'"),
        ([{"id": "r1", "type": "utilization_pct", "threshold": True}], "got boolean"),
        ([{"id": "r1", "type": "utilization_pct", "threshold": -1}], ">= 0"),
        ([{"id": "r1", "type": "utilization_pct", "threshold": 101}], "<= 100"),
        ([{"id": "r1", "type": "utilization_pct", "threshold": 80, "mode": "bad"}], "invalid 'mode'"),
        (
            [{"id": "r1", "type": "utilization_pct", "threshold": 80, "mode": "hysteresis"}],
            "recovery_threshold",
        ),
        (
            [
                {
                    "id": "r1",
                    "type": "utilization_pct",
                    "threshold": 80,
                    "mode": "always",
                    "recovery_threshold": 70,
                }
            ],
            "only allowed when mode is 'hysteresis'",
        ),
        (
            [
                {
                    "id": "r1",
                    "type": "utilization_pct",
                    "threshold": 80,
                    "mode": "hysteresis",
                    "recovery_threshold": 80,
                }
            ],
            "< 'threshold'",
        ),
        (
            [
                {
                    "id": "r1",
                    "type": "days_to_full",
                    "threshold": 7,
                    "mode": "hysteresis",
                    "recovery_threshold": 5,
                }
            ],
            "> 'threshold'",
        ),
        (
            [{"id": "r1", "type": "utilization_pct", "threshold": 80, "enabled": "yes"}],
            "boolean",
        ),
    ],
)
def test_load_rules_rejects_invalid_configs(
    tmp_path: Path, payload: object, expected_fragment: str
) -> None:
    path = _write_json(tmp_path, payload)
    with pytest.raises(InputValidationError, match=expected_fragment):
        load_rules(path)


def test_load_rules_rejects_malformed_json_syntax(tmp_path: Path) -> None:
    path = tmp_path / "bad.json"
    path.write_text("{bad json", encoding="utf-8")
    with pytest.raises(InputValidationError, match="Malformed JSON"):
        load_rules(path)

