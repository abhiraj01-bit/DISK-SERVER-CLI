"""Deterministic alert and summary output formatting."""

from __future__ import annotations

import math
from collections.abc import Sequence

from disk_monitor.analytics import AnalyticsBundle
from disk_monitor.models import Alert, Rule, RuleType, TriggerMode


def format_alerts(alerts: Sequence[Alert]) -> str:
    """Format alerts sorted by date, rule_id, and host for stdout output."""
    if not alerts:
        return "No alerts triggered."

    ordered = sorted(alerts, key=lambda alert: (alert.date, alert.rule_id, alert.host))
    lines = [
        (
            f"{alert.date.isoformat()} | {alert.rule_id} | {alert.host} | "
            f"{alert.rule_type.value} | {alert.message}"
        )
        for alert in ordered
    ]
    return "\n".join(lines)


def format_verbose_alerts(alerts: Sequence[Alert]) -> str:
    """Format alerts with severity, metric value, and threshold metadata."""
    if not alerts:
        return "No alerts triggered."

    ordered = sorted(alerts, key=lambda alert: (alert.date, alert.rule_id, alert.host))
    lines = [
        (
            f"{alert.date.isoformat()} | [{alert.severity.value.upper()}] | {alert.rule_id} | "
            f"{alert.host} | {alert.rule_type.value} | "
            f"value={alert.metric_value:.2f} threshold={alert.threshold:.2f} | {alert.message}"
        )
        for alert in ordered
    ]
    return "\n".join(lines)


def format_summary(bundle: AnalyticsBundle) -> str:
    """Render a compact fleet and host capacity summary block."""
    f = bundle.fleet
    lines = [
        "",
        "=== Fleet Summary ===",
        (
            f"Servers: {f.total_servers} total | "
            f"{f.healthy_servers} healthy | "
            f"{f.warning_servers} warning | "
            f"{f.critical_servers} critical"
        ),
        (
            f"Capacity: {f.total_used_gb:.2f} / {f.total_capacity_gb:.2f} GB used "
            f"({f.total_available_gb:.2f} GB available, avg {f.average_utilization_pct:.2f}%)"
        ),
        f"Alerts: {f.active_alerts} active | {f.total_alerts} historical",
    ]
    if bundle.hosts:
        lines.append("=== Host Status ===")
        for h in bundle.hosts:
            days = (
                "N/A"
                if h.estimated_days_to_full is None
                else ("Stable" if math.isinf(h.estimated_days_to_full) else f"{h.estimated_days_to_full:.1f}d")
            )
            lines.append(
                f"- {h.host} [{h.health.value}]: {h.used_gb:.1f}/{h.total_gb:.1f} GB "
                f"({h.utilization_pct:.1f}%), inodes {h.inode_pct:.1f}%, est full {days}"
            )
    return "\n".join(lines)


def format_rule_explanation(rules: Sequence[Rule], alerts: Sequence[Alert]) -> str:
    """Explain configured rules and how often each rule triggered."""
    counts: dict[str, int] = {}
    for alert in alerts:
        counts[alert.rule_id] = counts.get(alert.rule_id, 0) + 1

    lines = ["", "=== Rule Evaluation Explanation ==="]
    for rule in rules:
        op = "<=" if rule.type is RuleType.DAYS_TO_FULL else ">="
        status = "enabled" if rule.enabled else "disabled"
        extra = f", streak>={rule.streak_days}" if rule.streak_days > 1 else ""
        if rule.mode is TriggerMode.HYSTERESIS and rule.recovery_threshold is not None:
            extra += f", recovery={rule.recovery_threshold}"
        desc = f" — {rule.description}" if rule.description else ""
        lines.append(
            f"- {rule.id} ({status}, {rule.severity.value}): {rule.type.value} {op} {rule.threshold} "
            f"[mode={rule.mode.value}{extra}] -> {counts.get(rule.id, 0)} alert(s){desc}"
        )
    return "\n".join(lines)
