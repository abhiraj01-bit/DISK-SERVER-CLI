"""Report generation for alerts, server summaries, storage analytics, and forecasts."""

from __future__ import annotations

import csv
import io
import json
import math
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from disk_monitor.analytics import AnalyticsBundle
from disk_monitor.models import MonitorError, Snapshot


def _finite_or_none(value: float | None) -> float | None:
    """Convert non-finite floats (inf/nan) to None for clean JSON/CSV serialization."""
    if value is None or not math.isfinite(value):
        return None
    return round(value, 4)


def _format_days_str(value: float | None) -> str:
    """Format estimated days to full as a readable string."""
    if value is None:
        return "N/A"
    if math.isinf(value):
        return "Stable (no growth)"
    return f"{value:.2f}"


def _alert_to_dict(alert: Any) -> dict[str, Any]:
    return {
        "date": alert.date.isoformat(),
        "rule_id": alert.rule_id,
        "host": alert.host,
        "rule_type": alert.rule_type.value,
        "severity": alert.severity.value,
        "metric_value": _finite_or_none(alert.metric_value),
        "threshold": alert.threshold,
        "message": alert.message,
    }


def _host_to_dict(host: Any) -> dict[str, Any]:
    return {
        "host": host.host,
        "latest_date": host.latest_date.isoformat(),
        "health": host.health.value,
        "used_gb": round(host.used_gb, 4),
        "total_gb": round(host.total_gb, 4),
        "free_gb": round(host.free_gb, 4),
        "utilization_pct": round(host.utilization_pct, 2),
        "inode_pct": round(host.inode_pct, 2),
        "latest_daily_growth_gb": _finite_or_none(host.latest_daily_growth_gb),
        "average_daily_growth_gb": _finite_or_none(host.average_daily_growth_gb),
        "estimated_days_to_full": _finite_or_none(host.estimated_days_to_full),
        "predicted_full_date": (
            host.predicted_full_date.isoformat() if host.predicted_full_date else None
        ),
        "active_alerts_count": host.active_alerts_count,
        "total_alerts_count": host.total_alerts_count,
        "snapshot_count": host.snapshot_count,
    }


def _build_json_payload(report_kind: str, bundle: AnalyticsBundle) -> dict[str, Any]:
    """Assemble JSON export payload by report kind."""
    fleet_dict = {
        "total_servers": bundle.fleet.total_servers,
        "healthy_servers": bundle.fleet.healthy_servers,
        "warning_servers": bundle.fleet.warning_servers,
        "critical_servers": bundle.fleet.critical_servers,
        "average_utilization_pct": round(bundle.fleet.average_utilization_pct, 2),
        "total_used_gb": round(bundle.fleet.total_used_gb, 2),
        "total_capacity_gb": round(bundle.fleet.total_capacity_gb, 2),
        "total_available_gb": round(bundle.fleet.total_available_gb, 2),
        "active_alerts": bundle.fleet.active_alerts,
        "total_alerts": bundle.fleet.total_alerts,
        "latest_snapshot_date": (
            bundle.fleet.latest_snapshot_date.isoformat()
            if bundle.fleet.latest_snapshot_date
            else None
        ),
    }

    if report_kind == "alerts":
        return {"report_type": "alerts", "alerts": [_alert_to_dict(a) for a in bundle.alerts]}
    if report_kind == "servers":
        return {
            "report_type": "server_summaries",
            "fleet": fleet_dict,
            "servers": [_host_to_dict(h) for h in bundle.hosts],
        }
    if report_kind == "forecasts":
        return {
            "report_type": "capacity_forecasts",
            "note": "Forecasts are linear estimates based on average daily storage growth.",
            "forecasts": [
                {
                    "host": h.host,
                    "health": h.health.value,
                    "free_gb": round(h.free_gb, 2),
                    "average_daily_growth_gb": _finite_or_none(h.average_daily_growth_gb),
                    "estimated_days_to_full": _finite_or_none(h.estimated_days_to_full),
                    "predicted_full_date": (
                        h.predicted_full_date.isoformat() if h.predicted_full_date else None
                    ),
                }
                for h in bundle.hosts
            ],
        }
    if report_kind in ("analytics", "full"):
        return {
            "report_type": report_kind,
            "fleet": fleet_dict,
            "servers": [_host_to_dict(h) for h in bundle.hosts],
            "alerts_by_date": {d.isoformat(): count for d, count in bundle.alerts_by_date.items()},
            "alerts_by_rule_type": {k.value: v for k, v in bundle.alerts_by_rule_type.items()},
            "alerts_by_severity": {k.value: v for k, v in bundle.alerts_by_severity.items()},
            "alerts": [_alert_to_dict(a) for a in bundle.alerts],
        }
    raise MonitorError(f"Unsupported report kind: {report_kind!r}")


def _build_csv_text(
    report_kind: str,
    bundle: AnalyticsBundle,
    snapshots_by_host: Mapping[str, Sequence[Snapshot]] | None = None,
) -> str:
    """Serialize requested report kind into CSV text."""
    buf = io.StringIO(newline="")
    writer = csv.writer(buf)

    if report_kind == "alerts":
        writer.writerow(
            ["date", "rule_id", "host", "rule_type", "severity", "metric_value", "threshold", "message"]
        )
        for alert in bundle.alerts:
            writer.writerow(
                [
                    alert.date.isoformat(),
                    alert.rule_id,
                    alert.host,
                    alert.rule_type.value,
                    alert.severity.value,
                    f"{alert.metric_value:.4f}" if math.isfinite(alert.metric_value) else "N/A",
                    f"{alert.threshold:.4f}",
                    alert.message,
                ]
            )
    elif report_kind in ("servers", "full"):
        writer.writerow(
            [
                "host",
                "latest_date",
                "health",
                "used_gb",
                "total_gb",
                "free_gb",
                "utilization_pct",
                "inode_pct",
                "latest_daily_growth_gb",
                "average_daily_growth_gb",
                "estimated_days_to_full",
                "predicted_full_date",
                "active_alerts",
                "total_alerts",
            ]
        )
        for h in bundle.hosts:
            writer.writerow(
                [
                    h.host,
                    h.latest_date.isoformat(),
                    h.health.value,
                    f"{h.used_gb:.2f}",
                    f"{h.total_gb:.2f}",
                    f"{h.free_gb:.2f}",
                    f"{h.utilization_pct:.2f}",
                    f"{h.inode_pct:.2f}",
                    f"{h.latest_daily_growth_gb:.2f}" if h.latest_daily_growth_gb is not None else "N/A",
                    f"{h.average_daily_growth_gb:.2f}" if h.average_daily_growth_gb is not None else "N/A",
                    _format_days_str(h.estimated_days_to_full),
                    h.predicted_full_date.isoformat() if h.predicted_full_date else "N/A",
                    h.active_alerts_count,
                    h.total_alerts_count,
                ]
            )
    elif report_kind == "forecasts":
        writer.writerow(
            [
                "host",
                "health",
                "latest_date",
                "free_gb",
                "average_daily_growth_gb",
                "estimated_days_to_full",
                "predicted_full_date",
            ]
        )
        for h in bundle.hosts:
            writer.writerow(
                [
                    h.host,
                    h.health.value,
                    h.latest_date.isoformat(),
                    f"{h.free_gb:.2f}",
                    f"{h.average_daily_growth_gb:.2f}" if h.average_daily_growth_gb is not None else "N/A",
                    _format_days_str(h.estimated_days_to_full),
                    h.predicted_full_date.isoformat() if h.predicted_full_date else "N/A",
                ]
            )
    elif report_kind == "analytics":
        writer.writerow(["date", "host", "used_gb", "total_gb", "free_gb", "utilization_pct", "inode_pct"])
        if snapshots_by_host:
            rows = sorted(
                (snap for snaps in snapshots_by_host.values() for snap in snaps),
                key=lambda s: (s.date, s.host),
            )
            for snap in rows:
                writer.writerow(
                    [
                        snap.date.isoformat(),
                        snap.host,
                        f"{snap.used_gb:.2f}",
                        f"{snap.total_gb:.2f}",
                        f"{snap.free_gb:.2f}",
                        f"{snap.utilization_pct:.2f}",
                        f"{snap.inode_pct:.2f}",
                    ]
                )
    else:
        raise MonitorError(f"Unsupported report kind: {report_kind!r}")

    return buf.getvalue()


def _export_pdf(path: Path, report_kind: str, bundle: AnalyticsBundle) -> None:
    """Export a formatted summary PDF report using fpdf2."""
    try:
        from fpdf import FPDF, XPos, YPos
    except ImportError as exc:
        raise MonitorError(
            "PDF export requires 'fpdf2'. Install it with: pip install fpdf2"
        ) from exc

    pdf = FPDF()
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.add_page()
    pdf.set_font("Helvetica", "B", 16)
    pdf.cell(
        0,
        10,
        f"Server Disk Capacity Monitor - {report_kind.title()} Report",
        new_x=XPos.LMARGIN,
        new_y=YPos.NEXT,
    )

    pdf.set_font("Helvetica", "", 10)
    f = bundle.fleet
    pdf.cell(
        0,
        7,
        (
            f"Servers: {f.total_servers} (Healthy: {f.healthy_servers}, "
            f"Warning: {f.warning_servers}, Critical: {f.critical_servers}) | "
            f"Avg Util: {f.average_utilization_pct:.1f}% | Active Alerts: {f.active_alerts}"
        ),
        new_x=XPos.LMARGIN,
        new_y=YPos.NEXT,
    )
    pdf.cell(
        0,
        7,
        f"Total Capacity: {f.total_capacity_gb:.1f} GB | Used: {f.total_used_gb:.1f} GB | Available: {f.total_available_gb:.1f} GB",
        new_x=XPos.LMARGIN,
        new_y=YPos.NEXT,
    )
    pdf.ln(4)

    if report_kind in ("servers", "forecasts", "analytics", "full"):
        pdf.set_font("Helvetica", "B", 12)
        pdf.cell(0, 8, "Server Capacity & Forecast Summary", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        pdf.set_font("Helvetica", "", 9)
        for h in bundle.hosts:
            growth = (
                f"{h.average_daily_growth_gb:+.2f} GB/d"
                if h.average_daily_growth_gb is not None
                else "N/A"
            )
            days_str = _format_days_str(h.estimated_days_to_full)
            pdf.cell(
                0,
                6,
                (
                    f"{h.host} [{h.health.value}] | {h.used_gb:.1f}/{h.total_gb:.1f} GB "
                    f"({h.utilization_pct:.1f}%) | Inodes: {h.inode_pct:.1f}% | "
                    f"Avg Growth: {growth} | Est Days Left: {days_str}"
                ),
                new_x=XPos.LMARGIN,
                new_y=YPos.NEXT,
            )
        pdf.ln(4)

    if report_kind in ("alerts", "analytics", "full"):
        pdf.set_font("Helvetica", "B", 12)
        pdf.cell(0, 8, f"Triggered Alerts ({len(bundle.alerts)})", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        pdf.set_font("Helvetica", "", 9)
        if not bundle.alerts:
            pdf.cell(0, 6, "No alerts triggered.", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        else:
            for a in bundle.alerts:
                pdf.multi_cell(
                    0,
                    5,
                    f"{a.date.isoformat()} | [{a.severity.value.upper()}] {a.rule_id} | {a.host} | {a.message}",
                )

    pdf.output(str(path))


def export_report(
    path: Path,
    report_kind: str,
    fmt: str,
    bundle: AnalyticsBundle,
    snapshots_by_host: Mapping[str, Sequence[Snapshot]] | None = None,
) -> Path:
    """Export a report to JSON, CSV, or PDF and return the output path."""
    normalized_fmt = fmt.lower().lstrip(".")
    normalized_kind = report_kind.lower()
    path.parent.mkdir(parents=True, exist_ok=True)

    try:
        if normalized_fmt == "json":
            payload = _build_json_payload(normalized_kind, bundle)
            path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        elif normalized_fmt == "csv":
            csv_text = _build_csv_text(normalized_kind, bundle, snapshots_by_host)
            path.write_text(csv_text, encoding="utf-8")
        elif normalized_fmt == "pdf":
            _export_pdf(path, normalized_kind, bundle)
        else:
            raise MonitorError(
                f"Unsupported export format {fmt!r}; expected 'csv', 'json', or 'pdf'."
            )
    except OSError as exc:
        raise MonitorError(f"Failed to write report to {path}: {exc}") from exc

    return path

