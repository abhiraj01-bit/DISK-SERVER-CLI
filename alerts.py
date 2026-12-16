"""CLI entrypoint for Server Disk Capacity Monitor (`python alerts.py <csv> <rules>`)."""

from __future__ import annotations

from disk_monitor.cli import main

if __name__ == "__main__":
    raise SystemExit(main())

