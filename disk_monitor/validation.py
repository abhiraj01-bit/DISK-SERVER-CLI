"""Shared file-reading and numeric validation helpers."""

from __future__ import annotations

import math
from pathlib import Path

from disk_monitor.models import InputValidationError


def read_utf8_text(path: Path, label: str) -> str:
    """Read a UTF-8 file (stripping optional BOM) or raise InputValidationError."""
    if not path.exists():
        raise InputValidationError(f"{label} file not found: {path}")
    if not path.is_file():
        raise InputValidationError(f"{label} path is not a file: {path}")
    try:
        return path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as exc:
        raise InputValidationError(
            f"{label} file is not valid UTF-8 ({path}): {exc}"
        ) from exc
    except OSError as exc:
        raise InputValidationError(
            f"Unable to read {label} file ({path}): {exc}"
        ) from exc


def parse_finite_float(raw: object, context: str) -> float:
    """Parse a finite float while rejecting booleans, NaN, and Infinity."""
    if isinstance(raw, bool):
        raise InputValidationError(f"{context} must be a number, got boolean.")
    if isinstance(raw, (int, float)):
        value = float(raw)
    elif isinstance(raw, str):
        stripped = raw.strip()
        if not stripped:
            raise InputValidationError(f"{context} must not be empty.")
        try:
            value = float(stripped)
        except ValueError as exc:
            raise InputValidationError(
                f"{context} must be a valid number, got {raw!r}."
            ) from exc
    else:
        raise InputValidationError(
            f"{context} must be a number, got {type(raw).__name__}."
        )

    if not math.isfinite(value):
        raise InputValidationError(f"{context} must be a finite number, got {raw!r}.")
    return value


def parse_positive_int(raw: object, context: str) -> int:
    """Parse an integer >= 1 while rejecting booleans and floats."""
    if isinstance(raw, bool):
        raise InputValidationError(f"{context} must be an integer >= 1, got boolean.")
    if not isinstance(raw, int):
        raise InputValidationError(
            f"{context} must be an integer >= 1, got {type(raw).__name__}."
        )
    if raw < 1:
        raise InputValidationError(f"{context} must be >= 1, got {raw}.")
    return raw

