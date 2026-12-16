"""Core domain models, analytics summaries, and exceptions."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import StrEnum


class RuleType(StrEnum):
    """Supported disk and inode monitoring rule types."""

    UTILIZATION_PCT = "utilization_pct"
    DAILY_GROWTH_GB = "daily_growth_gb"
    DAYS_TO_FULL = "days_to_full"
    INODE_DIVERGENCE = "inode_divergence"


class TriggerMode(StrEnum):
    """Alert deduplication and state-tracking behavior."""

    ALWAYS = "always"
    FIRST_TRIGGER = "first_trigger"
    HYSTERESIS = "hysteresis"


class Severity(StrEnum):
    """Alert severity classification."""

    INFO = "info"
    WARNING = "warning"
    CRITICAL = "critical"


class HealthStatus(StrEnum):
    """Server capacity health status classification."""

    HEALTHY = "Healthy"
    WARNING = "Warning"
    CRITICAL = "Critical"


class MonitorError(Exception):
    """Base exception for expected monitor failures."""


class InputValidationError(MonitorError):
    """Raised when CSV snapshots or JSON rules are missing or malformed."""


@dataclass(frozen=True, slots=True)
class Snapshot:
    """Daily disk and inode usage snapshot for a single host."""

    date: date
    host: str
    used_gb: float
    total_gb: float
    inode_pct: float

    @property
    def utilization_pct(self) -> float:
        """Return disk space utilization as a percentage in [0, 100]."""
        return (self.used_gb / self.total_gb) * 100.0

    @property
    def free_gb(self) -> float:
        """Return remaining disk capacity in gigabytes."""
        return self.total_gb - self.used_gb


@dataclass(frozen=True, slots=True)
class Rule:
    """Configurable capacity monitoring rule."""

    id: str
    type: RuleType
    threshold: float
    mode: TriggerMode = TriggerMode.ALWAYS
    recovery_threshold: float | None = None
    enabled: bool = True
    description: str = ""
    streak_days: int = 1
    severity: Severity = Severity.WARNING


@dataclass(frozen=True, slots=True)
class Alert:
    """Deterministic alert emitted when a snapshot violates a rule."""

    date: date
    rule_id: str
    host: str
    rule_type: RuleType
    metric_value: float
    threshold: float
    message: str
    severity: Severity = Severity.WARNING


@dataclass(frozen=True, slots=True)
class HealthThresholds:
    """Configurable thresholds for server health classification (independent of rules)."""

    warning_utilization_pct: float = 75.0
    critical_utilization_pct: float = 90.0
    warning_days_to_full: float = 14.0
    critical_days_to_full: float = 7.0
    warning_inode_pct: float = 80.0
    critical_inode_pct: float = 95.0


@dataclass(frozen=True, slots=True)
class HostSummary:
    """Aggregated current status, growth analytics, and capacity forecast for one host."""

    host: str
    latest_date: date
    used_gb: float
    total_gb: float
    free_gb: float
    utilization_pct: float
    inode_pct: float
    latest_daily_growth_gb: float | None
    average_daily_growth_gb: float | None
    estimated_days_to_full: float | None
    predicted_full_date: date | None
    health: HealthStatus
    active_alerts_count: int
    total_alerts_count: int
    snapshot_count: int


@dataclass(frozen=True, slots=True)
class FleetSummary:
    """Fleet-wide summary metrics across all monitored servers."""

    total_servers: int
    healthy_servers: int
    warning_servers: int
    critical_servers: int
    average_utilization_pct: float
    total_used_gb: float
    total_capacity_gb: float
    total_available_gb: float
    active_alerts: int
    total_alerts: int
    latest_snapshot_date: date | None
