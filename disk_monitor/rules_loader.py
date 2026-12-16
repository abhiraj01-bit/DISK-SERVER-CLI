"""JSON rule configuration loader, validator, and safe writer."""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from disk_monitor.models import InputValidationError, Rule, RuleType, Severity, TriggerMode
from disk_monitor.validation import parse_finite_float, parse_positive_int, read_utf8_text

REQUIRED_RULE_KEYS: frozenset[str] = frozenset({"id", "type", "threshold"})
ALLOWED_RULE_KEYS: frozenset[str] = frozenset(
    {
        "id",
        "type",
        "threshold",
        "mode",
        "recovery_threshold",
        "enabled",
        "description",
        "streak_days",
        "severity",
    }
)
PERCENT_RULE_TYPES: frozenset[RuleType] = frozenset(
    {RuleType.UTILIZATION_PCT, RuleType.INODE_DIVERGENCE}
)


def _extract_rule_list(payload: Any) -> list[Any]:
    """Extract the raw list of rule objects from supported top-level JSON shapes."""
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        unexpected = set(payload.keys()) - {"rules"}
        if unexpected:
            raise InputValidationError(
                f"JSON top-level object contains unexpected key(s): {', '.join(sorted(unexpected))}. "
                "Expected a list of rules or {\"rules\": [...]}."
            )
        if "rules" not in payload or not isinstance(payload["rules"], list):
            raise InputValidationError(
                "JSON top-level object must contain a 'rules' array."
            )
        return payload["rules"]
    raise InputValidationError(
        "Rules JSON must be an array of rule objects or {\"rules\": [...]}."
    )


def _validate_threshold_bounds(rule_type: RuleType, value: float, context: str) -> None:
    """Validate domain bounds for threshold and recovery_threshold."""
    if value < 0.0:
        raise InputValidationError(f"{context} must be >= 0, got {value}.")
    if rule_type in PERCENT_RULE_TYPES and value > 100.0:
        raise InputValidationError(
            f"{context} for {rule_type.value} must be <= 100, got {value}."
        )


def _parse_rule(raw: Any, index: int, seen_ids: set[str]) -> Rule:
    """Validate and construct a single Rule object."""
    ctx = f"Rule[{index}]"
    if not isinstance(raw, dict):
        raise InputValidationError(f"{ctx} must be a JSON object.")

    missing = REQUIRED_RULE_KEYS - set(raw.keys())
    if missing:
        raise InputValidationError(
            f"{ctx} missing required field(s): {', '.join(sorted(missing))}."
        )

    unknown = set(raw.keys()) - ALLOWED_RULE_KEYS
    if unknown:
        raise InputValidationError(
            f"{ctx} contains unknown field(s): {', '.join(sorted(unknown))}."
        )

    raw_id = raw["id"]
    if not isinstance(raw_id, str) or not raw_id.strip():
        raise InputValidationError(f"{ctx} 'id' must be a non-empty string.")
    rule_id = raw_id.strip()
    if rule_id in seen_ids:
        raise InputValidationError(f"Duplicate rule id {rule_id!r} at {ctx}.")
    seen_ids.add(rule_id)

    raw_type = raw["type"]
    if not isinstance(raw_type, str):
        raise InputValidationError(f"{ctx} ({rule_id}) 'type' must be a string.")
    try:
        rule_type = RuleType(raw_type)
    except ValueError as exc:
        valid_types = ", ".join(t.value for t in RuleType)
        raise InputValidationError(
            f"{ctx} ({rule_id}) invalid 'type' {raw_type!r}; expected one of: {valid_types}."
        ) from exc

    threshold = parse_finite_float(raw["threshold"], f"{ctx} ({rule_id}) 'threshold'")
    _validate_threshold_bounds(rule_type, threshold, f"{ctx} ({rule_id}) 'threshold'")

    raw_mode = raw.get("mode", TriggerMode.ALWAYS.value)
    if not isinstance(raw_mode, str):
        raise InputValidationError(f"{ctx} ({rule_id}) 'mode' must be a string.")
    try:
        mode = TriggerMode(raw_mode)
    except ValueError as exc:
        valid_modes = ", ".join(m.value for m in TriggerMode)
        raise InputValidationError(
            f"{ctx} ({rule_id}) invalid 'mode' {raw_mode!r}; expected one of: {valid_modes}."
        ) from exc

    raw_recovery = raw.get("recovery_threshold")
    recovery_threshold: float | None = None
    if mode is TriggerMode.HYSTERESIS:
        if raw_recovery is None:
            raise InputValidationError(
                f"{ctx} ({rule_id}) 'recovery_threshold' is required when mode is 'hysteresis'."
            )
        recovery_threshold = parse_finite_float(
            raw_recovery, f"{ctx} ({rule_id}) 'recovery_threshold'"
        )
        _validate_threshold_bounds(
            rule_type, recovery_threshold, f"{ctx} ({rule_id}) 'recovery_threshold'"
        )
        if rule_type is RuleType.DAYS_TO_FULL:
            if recovery_threshold <= threshold:
                raise InputValidationError(
                    f"{ctx} ({rule_id}) 'recovery_threshold' ({recovery_threshold}) must be "
                    f"> 'threshold' ({threshold}) for 'days_to_full'."
                )
        elif recovery_threshold >= threshold:
            raise InputValidationError(
                f"{ctx} ({rule_id}) 'recovery_threshold' ({recovery_threshold}) must be "
                f"< 'threshold' ({threshold}) for '{rule_type.value}'."
            )
    elif raw_recovery is not None:
        raise InputValidationError(
            f"{ctx} ({rule_id}) 'recovery_threshold' is only allowed when mode is 'hysteresis'."
        )

    enabled = raw.get("enabled", True)
    if not isinstance(enabled, bool):
        raise InputValidationError(f"{ctx} ({rule_id}) 'enabled' must be a boolean.")

    description = raw.get("description", "")
    if not isinstance(description, str):
        raise InputValidationError(f"{ctx} ({rule_id}) 'description' must be a string.")

    streak_days = parse_positive_int(
        raw.get("streak_days", 1),
        f"{ctx} ({rule_id}) 'streak_days'",
    )

    raw_severity = raw.get("severity", Severity.WARNING.value)
    if not isinstance(raw_severity, str):
        raise InputValidationError(f"{ctx} ({rule_id}) 'severity' must be a string.")
    try:
        severity = Severity(raw_severity.lower())
    except ValueError as exc:
        valid_sev = ", ".join(s.value for s in Severity)
        raise InputValidationError(
            f"{ctx} ({rule_id}) invalid 'severity' {raw_severity!r}; expected one of: {valid_sev}."
        ) from exc

    return Rule(
        id=rule_id,
        type=rule_type,
        threshold=threshold,
        mode=mode,
        recovery_threshold=recovery_threshold,
        enabled=enabled,
        description=description,
        streak_days=streak_days,
        severity=severity,
    )


def validate_rule_payload(payload: Any) -> list[Rule]:
    """Validate an in-memory decoded JSON payload and return Rule objects."""
    raw_rules = _extract_rule_list(payload)
    seen_ids: set[str] = set()
    return [_parse_rule(item, idx, seen_ids) for idx, item in enumerate(raw_rules)]


def load_rules(path: Path) -> list[Rule]:
    """Load and validate monitoring rules from a JSON file."""
    content = read_utf8_text(path, "Rules JSON")
    try:
        payload = json.loads(content)
    except json.JSONDecodeError as exc:
        raise InputValidationError(
            f"Malformed JSON in rules file ({path}) at line {exc.lineno}, column {exc.colno}: {exc.msg}"
        ) from exc

    return validate_rule_payload(payload)


def rule_to_dict(rule: Rule) -> dict[str, Any]:
    """Serialize a Rule into a clean JSON-compatible dictionary."""
    data: dict[str, Any] = {
        "id": rule.id,
        "type": rule.type.value,
        "threshold": rule.threshold,
        "mode": rule.mode.value,
    }
    if rule.mode is TriggerMode.HYSTERESIS and rule.recovery_threshold is not None:
        data["recovery_threshold"] = rule.recovery_threshold
    if rule.streak_days != 1:
        data["streak_days"] = rule.streak_days
    if rule.severity is not Severity.WARNING:
        data["severity"] = rule.severity.value
    if not rule.enabled:
        data["enabled"] = rule.enabled
    if rule.description:
        data["description"] = rule.description
    return data


def save_rules(path: Path, rules: Sequence[Rule]) -> None:
    """Validate and atomically write rules back to JSON, preserving top-level container shape."""
    serialized_rules = [rule_to_dict(rule) for rule in rules]

    # Preserve existing list vs {"rules": [...]} wrapper when updating an existing file.
    wrap_in_object = False
    if path.exists() and path.is_file():
        try:
            existing = json.loads(read_utf8_text(path, "Rules JSON"))
            if isinstance(existing, dict) and "rules" in existing:
                wrap_in_object = True
        except InputValidationError:
            wrap_in_object = False
        except json.JSONDecodeError:
            wrap_in_object = False

    payload: Any = {"rules": serialized_rules} if wrap_in_object else serialized_rules
    validate_rule_payload(payload)

    tmp_path = path.with_suffix(f"{path.suffix}.tmp")
    tmp_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    tmp_path.replace(path)
