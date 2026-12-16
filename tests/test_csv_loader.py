"""Tests for CSV snapshot loading and validation."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from disk_monitor.csv_loader import load_snapshots
from disk_monitor.models import InputValidationError


def _write_csv(tmp_path: Path, text: str, name: str = "disk.csv") -> Path:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def test_load_snapshots_sorts_out_of_order_dates_per_host(tmp_path: Path) -> None:
    csv_path = _write_csv(
        tmp_path,
        "\n".join(
            [
                "date,host,used_gb,total_gb,inode_pct",
                "2026-12-03,web-02,60,100,40",
                "2026-12-05,web-01,90,100,50",
                "2026-12-01,web-01,70,100,45",
                "",
                "2026-12-01,web-02,50,100,35",
                "2026-12-03,web-01,80,100,48",
            ]
        ),
    )

    result = load_snapshots(csv_path)

    assert list(result.keys()) == ["web-01", "web-02"]
    assert [s.date for s in result["web-01"]] == [
        date(2026, 12, 1),
        date(2026, 12, 3),
        date(2026, 12, 5),
    ]
    assert [s.used_gb for s in result["web-01"]] == [70.0, 80.0, 90.0]
    assert [s.date for s in result["web-02"]] == [
        date(2026, 12, 1),
        date(2026, 12, 3),
    ]


def test_load_snapshots_handles_utf8_bom_and_header_only(tmp_path: Path) -> None:
    csv_path = tmp_path / "bom.csv"
    csv_path.write_text("date,host,used_gb,total_gb,inode_pct\n", encoding="utf-8-sig")

    assert load_snapshots(csv_path) == {}


@pytest.mark.parametrize(
    ("content", "expected_fragment"),
    [
        ("", "empty"),
        ("date,host,used_gb,total_gb\n2026-12-01,h1,10,100\n", "missing required"),
        ("date,host,used_gb,total_gb,inode_pct,extra\n", "unexpected column"),
        ("date,host,used_gb,total_gb,host\n", "duplicate columns"),
        ("date,host,used_gb,total_gb,inode_pct\n2026-12-01,h1,10,100\n", "missing columns"),
        ("date,host,used_gb,total_gb,inode_pct\n2026-12-01,h1,10,100,20,99\n", "too many columns"),
        ("date,host,used_gb,total_gb,inode_pct\n2026/12/01,h1,10,100,20\n", "YYYY-MM-DD"),
        ("date,host,used_gb,total_gb,inode_pct\n20261201,h1,10,100,20\n", "YYYY-MM-DD"),
        ("date,host,used_gb,total_gb,inode_pct\n2026-12-01,   ,10,100,20\n", "'host' must not be empty"),
        ("date,host,used_gb,total_gb,inode_pct\n2026-12-01,h1,-1,100,20\n", "used_gb"),
        ("date,host,used_gb,total_gb,inode_pct\n2026-12-01,h1,10,0,20\n", "total_gb"),
        ("date,host,used_gb,total_gb,inode_pct\n2026-12-01,h1,110,100,20\n", "cannot exceed"),
        ("date,host,used_gb,total_gb,inode_pct\n2026-12-01,h1,10,100,101\n", "inode_pct"),
        ("date,host,used_gb,total_gb,inode_pct\n2026-12-01,h1,nan,100,20\n", "finite number"),
        (
            "date,host,used_gb,total_gb,inode_pct\n"
            "2026-12-01,h1,10,100,20\n"
            "2026-12-01,h1,15,100,25\n",
            "duplicate snapshot",
        ),
    ],
)
def test_load_snapshots_rejects_malformed_csv(
    tmp_path: Path, content: str, expected_fragment: str
) -> None:
    csv_path = _write_csv(tmp_path, content)
    with pytest.raises(InputValidationError, match=expected_fragment):
        load_snapshots(csv_path)


def test_load_snapshots_rejects_missing_and_invalid_utf8_files(tmp_path: Path) -> None:
    with pytest.raises(InputValidationError, match="not found"):
        load_snapshots(tmp_path / "missing.csv")

    with pytest.raises(InputValidationError, match="not a file"):
        load_snapshots(tmp_path)

    bad_utf8 = tmp_path / "bad.csv"
    bad_utf8.write_bytes(b"\xff\xfe\x00\x00")
    with pytest.raises(InputValidationError, match="UTF-8"):
        load_snapshots(bad_utf8)

