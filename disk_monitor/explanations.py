"""Structured human-readable explanations and remediation guidance for triggered alerts."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from disk_monitor.models import Alert, Rule, RuleType, Severity, TriggerMode

_RULE_TITLES: dict[RuleType, str] = {
    RuleType.UTILIZATION_PCT: "High Disk Utilization",
    RuleType.DAILY_GROWTH_GB: "Rapid Daily Storage Growth",
    RuleType.DAYS_TO_FULL: "Low Capacity Runway (Days to Full)",
    RuleType.INODE_DIVERGENCE: "High Inode vs Disk Divergence",
}

_RULE_ACTIONS: dict[RuleType, str] = {
    RuleType.UTILIZATION_PCT: (
        "Review large files, application logs, and stale temporary data. "
        "Clean up unused artifacts or expand disk capacity if growth continues."
    ),
    RuleType.DAILY_GROWTH_GB: (
        "Inspect recent deployments, log bursts, backups, or runaway jobs causing "
        "rapid writes. Add log rotation or throttle high-volume writers."
    ),
    RuleType.DAYS_TO_FULL: (
        "Prioritize capacity planning immediately: free space or provision additional "
        "storage before the projected exhaustion date."
    ),
    RuleType.INODE_DIVERGENCE: (
        "Search for directories containing excessive small files (e.g., spool, cache, "
        "session, or mail queues) and purge or archive them to reclaim inodes."
    ),
}


@dataclass(frozen=True, slots=True)
class AlertExplanation:
    """Complete 7-point explanation for a triggered monitoring alert."""

    title: str
    server: str
    rule_id: str
    rule_type: RuleType
    date: date
    severity: Severity
    observed_label: str
    threshold_label: str
    what_happened: str
    why_triggered: str
    suggested_action: str


def _format_rule_values(rule_type: RuleType, metric_value: float, threshold: float) -> tuple[str, str]:
    """Return human-readable (observed, threshold) labels with appropriate units."""
    if rule_type is RuleType.UTILIZATION_PCT:
        return f"{metric_value:.2f}%", f"{threshold:.2f}%"
    if rule_type is RuleType.DAILY_GROWTH_GB:
        return f"{metric_value:.2f} GB/day", f"{threshold:.2f} GB/day"
    if rule_type is RuleType.DAYS_TO_FULL:
        return f"{metric_value:.2f} days", f"{threshold:.2f} days"
    if rule_type is RuleType.INODE_DIVERGENCE:
        return f"{metric_value:.2f}%", f"{threshold:.2f}%"
    return f"{metric_value:.2f}", f"{threshold:.2f}"


def explain_alert(alert: Alert, rule: Rule | None = None) -> AlertExplanation:
    """Build a structured 7-point explanation for a monitoring alert."""
    title = _RULE_TITLES[alert.rule_type]
    observed, threshold = _format_rule_values(
        alert.rule_type, alert.metric_value, alert.threshold
    )

    if alert.rule_type is RuleType.UTILIZATION_PCT:
        what = f"Disk utilization on {alert.host} reached {observed} on {alert.date.isoformat()}."
        why = f"Observed disk utilization ({observed}) met or exceeded the configured threshold ({threshold})."
    elif alert.rule_type is RuleType.DAILY_GROWTH_GB:
        what = f"Storage on {alert.host} grew by {observed} on {alert.date.isoformat()}."
        why = f"Observed daily storage growth ({observed}) met or exceeded the configured threshold ({threshold})."
    elif alert.rule_type is RuleType.DAYS_TO_FULL:
        what = f"Estimated remaining runway on {alert.host} dropped to {observed} on {alert.date.isoformat()}."
        why = f"Projected days until full ({observed}) fell at or below the configured limit ({threshold})."
    else:
        what = f"Inode usage diverged from disk usage by {observed} on {alert.host} ({alert.date.isoformat()})."
        why = f"Inode-to-disk divergence ({observed}) met or exceeded the configured threshold ({threshold})."

    if rule is not None:
        if rule.streak_days > 1:
            why += f" Condition persisted for {rule.streak_days} consecutive snapshot(s)."
        if rule.mode is TriggerMode.FIRST_TRIGGER:
            why += " Rule uses first-trigger mode (fires once per incident until recovery)."
        elif rule.mode is TriggerMode.HYSTERESIS and rule.recovery_threshold is not None:
            why += (
                f" Rule uses hysteresis mode (remains active until metric recovers past "
                f"{rule.recovery_threshold:.2f})."
            )

    return AlertExplanation(
        title=title,
        server=alert.host,
        rule_id=alert.rule_id,
        rule_type=alert.rule_type,
        date=alert.date,
        severity=alert.severity,
        observed_label=observed,
        threshold_label=threshold,
        what_happened=what,
        why_triggered=why,
        suggested_action=_RULE_ACTIONS[alert.rule_type],
    )


def format_alert_explanation_text(exp: AlertExplanation) -> str:
    """Format an AlertExplanation as clean, readable multi-line text."""
    return (
        f"Server: {exp.server}   |   Date: {exp.date.isoformat()}   |   Severity: {exp.severity.value.upper()}\n"
        f"Alert: {exp.title} (Rule ID: {exp.rule_id} / {exp.rule_type.value})\n\n"
        f"Observed value: {exp.observed_label}\n"
        f"Configured threshold: {exp.threshold_label}\n\n"
        f"What happened:\n{exp.what_happened}\n\n"
        f"Why it triggered:\n{exp.why_triggered}\n\n"
        f"Suggested action:\n{exp.suggested_action}"
    )

