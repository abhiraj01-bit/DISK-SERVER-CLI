"""Command-line interface for the Server Disk Capacity Monitor."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from disk_monitor.analytics import build_analytics_bundle
from disk_monitor.csv_loader import load_snapshots
from disk_monitor.evaluator import evaluate_rules
from disk_monitor.formatter import (
    format_alerts,
    format_rule_explanation,
    format_summary,
    format_verbose_alerts,
)
from disk_monitor.models import MonitorError
from disk_monitor.report_generator import export_report
from disk_monitor.rules_loader import load_rules

APP_VERSION = "2.0.0"


def build_parser() -> argparse.ArgumentParser:
    """Create the CLI argument parser preserving original positional arguments."""
    parser = argparse.ArgumentParser(
        prog="alerts.py",
        description=(
            "Evaluate daily disk and inode usage snapshots against configurable "
            "capacity monitoring rules."
        ),
    )
    parser.add_argument(
        "csv_path",
        type=Path,
        help="Path to the CSV file containing daily disk usage snapshots.",
    )
    parser.add_argument(
        "rules_path",
        type=Path,
        help="Path to the JSON file containing monitoring rules.",
    )
    parser.add_argument(
        "--summary",
        action="store_true",
        help="Append fleet and host capacity summary after alerts.",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Include severity, metric value, and threshold details in alert lines.",
    )
    parser.add_argument(
        "--explain",
        action="store_true",
        help="Include rule evaluation breakdown and trigger counts.",
    )
    parser.add_argument(
        "--export",
        type=Path,
        default=None,
        metavar="PATH",
        help="Optional output path to export full report (.json, .csv, or .pdf).",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"Server Disk Capacity Monitor {APP_VERSION}",
    )
    return parser


def run(
    csv_path: Path,
    rules_path: Path,
    *,
    summary: bool = False,
    verbose: bool = False,
    explain: bool = False,
    export_path: Path | None = None,
) -> str:
    """Load inputs, evaluate rules, optionally export, and return formatted CLI output."""
    snapshots_by_host = load_snapshots(csv_path)
    rules = load_rules(rules_path)
    alerts = evaluate_rules(snapshots_by_host, rules)

    sections = [format_verbose_alerts(alerts) if verbose else format_alerts(alerts)]

    bundle = None
    if summary or export_path is not None:
        bundle = build_analytics_bundle(snapshots_by_host, rules)

    if summary and bundle is not None:
        sections.append(format_summary(bundle))
    if explain:
        sections.append(format_rule_explanation(rules, alerts))
    if export_path is not None and bundle is not None:
        ext = export_path.suffix.lower().lstrip(".") or "json"
        export_report(export_path, "full", ext, bundle, snapshots_by_host)
        sections.append(f"\nExported full report to {export_path}")

    return "\n".join(sections)


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint returning a process exit code."""
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        output = run(
            args.csv_path,
            args.rules_path,
            summary=args.summary,
            verbose=args.verbose,
            explain=args.explain,
            export_path=args.export,
        )
    except MonitorError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    print(output)
    return 0
