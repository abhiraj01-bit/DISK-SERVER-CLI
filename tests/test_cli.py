"""End-to-end CLI tests for alerts.py."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
ALERTS_SCRIPT = PROJECT_ROOT / "alerts.py"


def _run_cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(ALERTS_SCRIPT), *args],
        capture_output=True,
        text=True,
        check=False,
    )


def test_cli_end_to_end_sorted_output(tmp_path: Path) -> None:
    csv_file = tmp_path / "disk_usage.csv"
    csv_file.write_text(
        "\n".join(
            [
                "date,host,used_gb,total_gb,inode_pct",
                "2026-12-02,web-01,90,100,40",
                "2026-12-01,web-01,70,100,95",
            ]
        ),
        encoding="utf-8",
    )
    rules_file = tmp_path / "rules.json"
    rules_file.write_text(
        json.dumps(
            [
                {"id": "z-util", "type": "utilization_pct", "threshold": 85},
                {"id": "a-inode", "type": "inode_divergence", "threshold": 20},
            ]
        ),
        encoding="utf-8",
    )

    proc = _run_cli(str(csv_file), str(rules_file))

    assert proc.returncode == 0
    assert proc.stderr == ""
    lines = proc.stdout.strip().splitlines()
    assert len(lines) == 2
    assert lines[0].startswith("2026-12-01 | a-inode | web-01 | inode_divergence |")
    assert lines[1].startswith("2026-12-02 | z-util | web-01 | utilization_pct |")


def test_cli_no_alerts_triggered(tmp_path: Path) -> None:
    csv_file = tmp_path / "disk_usage.csv"
    csv_file.write_text(
        "date,host,used_gb,total_gb,inode_pct\n2026-12-01,web-01,10,100,10\n",
        encoding="utf-8",
    )
    rules_file = tmp_path / "rules.json"
    rules_file.write_text(
        json.dumps([{"id": "util-90", "type": "utilization_pct", "threshold": 90}]),
        encoding="utf-8",
    )

    proc = _run_cli(str(csv_file), str(rules_file))

    assert proc.returncode == 0
    assert proc.stdout.strip() == "No alerts triggered."
    assert proc.stderr == ""


def test_cli_reports_validation_errors_with_nonzero_exit(tmp_path: Path) -> None:
    bad_csv = tmp_path / "bad.csv"
    bad_csv.write_text("date,host\n2026-12-01,web-01\n", encoding="utf-8")
    rules_file = tmp_path / "rules.json"
    rules_file.write_text("[]", encoding="utf-8")

    proc = _run_cli(str(bad_csv), str(rules_file))

    assert proc.returncode == 1
    assert proc.stdout == ""
    assert proc.stderr.startswith("Error: CSV header missing required column(s):")


def test_cli_optional_summary_verbose_explain_and_export(tmp_path: Path) -> None:
    csv_file = tmp_path / "disk_usage.csv"
    csv_file.write_text(
        "\n".join(
            [
                "date,host,used_gb,total_gb,inode_pct",
                "2026-12-01,web-01,70,100,40",
                "2026-12-02,web-01,90,100,45",
            ]
        ),
        encoding="utf-8",
    )
    rules_file = tmp_path / "rules.json"
    rules_file.write_text(
        json.dumps([{"id": "util-85", "type": "utilization_pct", "threshold": 85, "severity": "critical"}]),
        encoding="utf-8",
    )
    export_file = tmp_path / "out.json"

    proc = _run_cli(
        str(csv_file),
        str(rules_file),
        "--summary",
        "--verbose",
        "--explain",
        "--export",
        str(export_file),
    )

    assert proc.returncode == 0
    assert "[CRITICAL]" in proc.stdout
    assert "=== Fleet Summary ===" in proc.stdout
    assert "=== Rule Evaluation Explanation ===" in proc.stdout
    assert export_file.exists()
    exported = json.loads(export_file.read_text(encoding="utf-8"))
    assert exported["fleet"]["total_servers"] == 1
    assert len(exported["alerts"]) == 1


def test_cli_version_flag() -> None:
    proc = _run_cli("--version")
    assert proc.returncode == 0
    assert "Server Disk Capacity Monitor" in proc.stdout

