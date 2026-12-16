"""Tests for the Textual Terminal User Interface."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from textual.widgets import DataTable, Input, Select

from disk_monitor.tui.app import AlertExplanationScreen, DiskMonitorTUI, ServerDetailsScreen


def test_tui_launch_navigation_filtering_and_details(tmp_path: Path) -> None:
    csv_file = tmp_path / "disk.csv"
    csv_file.write_text(
        "\n".join(
            [
                "date,host,used_gb,total_gb,inode_pct",
                "2026-12-02,web-01,85,100,45",
                "2026-12-01,web-01,70,100,40",
                "2026-12-02,db-01,92,100,88",
            ]
        ),
        encoding="utf-8",
    )
    rules_file = tmp_path / "rules.json"
    rules_file.write_text(
        json.dumps(
            [
                {"id": "util-80", "type": "utilization_pct", "threshold": 80, "severity": "warning"},
                {"id": "util-90", "type": "utilization_pct", "threshold": 90, "severity": "critical"},
            ]
        ),
        encoding="utf-8",
    )

    async def _run() -> None:
        app = DiskMonitorTUI(csv_path=csv_file, rules_path=rules_file)
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            assert app.bundle is not None
            assert app.bundle.fleet.total_servers == 2
            assert app.bundle.fleet.total_alerts == 3

            for view in ("servers", "alerts", "analytics", "config", "help", "whatif", "demo", "dashboard"):
                app.action_switch_view(view)
                await pilot.pause()
                assert app.active_view == view

            # Filter Alert Center by severity and open AlertExplanationScreen
            app.action_switch_view("alerts")
            await pilot.pause()
            alerts_table = app.query_one("#alerts-table", DataTable)
            assert alerts_table.row_count == 3

            alerts_table.action_select_cursor()
            await pilot.pause()
            assert isinstance(app.screen, AlertExplanationScreen)
            await pilot.press("escape")
            await pilot.pause()
            assert not isinstance(app.screen, AlertExplanationScreen)

            app.query_one("#alert-filter-severity", Select).value = "critical"
            await pilot.pause()
            assert alerts_table.row_count == 1

            app.query_one("#alert-filter-host", Input).value = "web-01"
            await pilot.pause()
            assert alerts_table.row_count == 0

            # Step Live Demo in TUI
            app.action_switch_view("demo")
            await pilot.pause()
            app._handle_demo_step()
            await pilot.pause()
            assert app.demo_simulator.step_count == 1

            # Open Server Details modal for db-01 and dismiss it
            app.action_switch_view("servers")
            await pilot.pause()
            servers_table = app.query_one("#servers-table", DataTable)
            assert servers_table.row_count == 2
            servers_table.action_select_cursor()
            await pilot.pause()
            assert isinstance(app.screen, ServerDetailsScreen)
            await pilot.press("escape")
            await pilot.pause()
            assert not isinstance(app.screen, ServerDetailsScreen)

            # Invalid CSV path handled gracefully
            bad_csv = tmp_path / "bad.csv"
            bad_csv.write_text("wrong,cols\n", encoding="utf-8")
            assert app.load_from_paths(bad_csv, rules_file) is False
            assert app.last_error is not None

    asyncio.run(_run())


def test_tui_handles_empty_dataset(tmp_path: Path) -> None:
    empty_csv = tmp_path / "empty.csv"
    empty_csv.write_text("date,host,used_gb,total_gb,inode_pct\n", encoding="utf-8")
    rules_file = tmp_path / "rules.json"
    rules_file.write_text("[]", encoding="utf-8")

    async def _run() -> None:
        app = DiskMonitorTUI(csv_path=empty_csv, rules_path=rules_file)
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            assert app.bundle is not None
            assert app.bundle.fleet.total_servers == 0
            assert app.bundle.fleet.total_alerts == 0

    asyncio.run(_run())
