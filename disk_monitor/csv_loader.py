"""CSV snapshot loader and domain validator."""

from __future__ import annotations

import csv
import io
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path

from disk_monitor.models import InputValidationError, Snapshot
from disk_monitor.validation import parse_finite_float, read_utf8_text

REQUIRED_COLUMNS: tuple[str, ...] = (
    "date",
    "host",
    "used_gb",
    "total_gb",
    "inode_pct",
)


def _parse_iso_date(raw: str, line_no: int) -> date:
    """Parse a strict YYYY-MM-DD date string."""
    cleaned = raw.strip()
    if not cleaned:
        raise InputValidationError(f"CSV line {line_no}: 'date' must not be empty.")
    try:
        return datetime.strptime(cleaned, "%Y-%m-%d").date()
    except ValueError as exc:
        raise InputValidationError(
            f"CSV line {line_no}: invalid 'date' {raw!r}; expected YYYY-MM-DD."
        ) from exc


def _validate_headers(fieldnames: list[str] | None) -> None:
    """Ensure CSV headers are present, unique, and contain all required columns."""
    if fieldnames is None:
        raise InputValidationError("CSV file is empty and missing a header row.")

    cleaned = [name.strip() for name in fieldnames]
    if len(cleaned) != len(set(cleaned)):
        raise InputValidationError(f"CSV header contains duplicate columns: {fieldnames}")

    missing = [col for col in REQUIRED_COLUMNS if col not in cleaned]
    if missing:
        raise InputValidationError(
            f"CSV header missing required column(s): {', '.join(missing)}. "
            f"Expected: {', '.join(REQUIRED_COLUMNS)}."
        )

    extra = [col for col in cleaned if col not in REQUIRED_COLUMNS]
    if extra:
        raise InputValidationError(
            f"CSV header contains unexpected column(s): {', '.join(extra)}. "
            f"Expected: {', '.join(REQUIRED_COLUMNS)}."
        )


def load_snapshots(path: Path) -> dict[str, list[Snapshot]]:
    """Load CSV usage snapshots, validate rows, and sort chronologically per host."""
    content = read_utf8_text(path, "CSV")
    if not content.strip():
        raise InputValidationError("CSV file is empty and missing a header row.")

    reader = csv.DictReader(io.StringIO(content, newline=""))
    _validate_headers(list(reader.fieldnames) if reader.fieldnames is not None else None)
    # Normalize header whitespace once validated.
    reader.fieldnames = [name.strip() for name in reader.fieldnames or ()]

    by_host: dict[str, list[Snapshot]] = defaultdict(list)
    seen_keys: dict[tuple[str, date], int] = {}

    for line_no, row in enumerate(reader, start=2):
        # Skip completely blank lines in the CSV body.
        if all((v is None or not v.strip()) for v in row.values()) and None not in row:
            continue

        if None in row:
            raise InputValidationError(
                f"CSV line {line_no}: too many columns (expected {len(REQUIRED_COLUMNS)})."
            )
        if any(row[col] is None for col in REQUIRED_COLUMNS):
            raise InputValidationError(
                f"CSV line {line_no}: missing columns (expected {len(REQUIRED_COLUMNS)})."
            )

        snap_date = _parse_iso_date(row["date"], line_no)
        host = row["host"].strip()
        if not host:
            raise InputValidationError(f"CSV line {line_no}: 'host' must not be empty.")

        used_gb = parse_finite_float(row["used_gb"], f"CSV line {line_no} 'used_gb'")
        total_gb = parse_finite_float(row["total_gb"], f"CSV line {line_no} 'total_gb'")
        inode_pct = parse_finite_float(row["inode_pct"], f"CSV line {line_no} 'inode_pct'")

        if total_gb <= 0.0:
            raise InputValidationError(
                f"CSV line {line_no}: 'total_gb' must be > 0, got {total_gb}."
            )
        if used_gb < 0.0:
            raise InputValidationError(
                f"CSV line {line_no}: 'used_gb' must be >= 0, got {used_gb}."
            )
        if used_gb > total_gb:
            raise InputValidationError(
                f"CSV line {line_no}: 'used_gb' ({used_gb}) cannot exceed 'total_gb' ({total_gb})."
            )
        if not (0.0 <= inode_pct <= 100.0):
            raise InputValidationError(
                f"CSV line {line_no}: 'inode_pct' must be between 0 and 100, got {inode_pct}."
            )

        dedup_key = (host, snap_date)
        if dedup_key in seen_keys:
            first_line = seen_keys[dedup_key]
            raise InputValidationError(
                f"CSV line {line_no}: duplicate snapshot for host {host!r} on "
                f"{snap_date.isoformat()} (first seen on line {first_line})."
            )
        seen_keys[dedup_key] = line_no

        by_host[host].append(
            Snapshot(
                date=snap_date,
                host=host,
                used_gb=used_gb,
                total_gb=total_gb,
                inode_pct=inode_pct,
            )
        )

    return {
        host: sorted(snaps, key=lambda snap: snap.date)
        for host, snaps in sorted(by_host.items())
    }

