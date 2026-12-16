"""Tests for the CustomTkinter Desktop GUI and Matplotlib chart rendering."""

from __future__ import annotations

import json
from pathlib import Path

from matplotlib.figure import Figure

from disk_monitor.gui.app import DiskMonitorGUI
from disk_monitor.gui.charts import CHART_TYPES, render_chart
from disk_monitor.gui.theme import get_palette


def test_gui_launch_navigation_charts_theme_and_rule_editing(tmp_path: Path) -> None:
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
        json.dumps([{"id": "util-80", "type": "utilization_pct", "threshold": 80}]),
        encoding="utf-8",
    )

    app = DiskMonitorGUI(csv_path=csv_file, rules_path=rules_file)
    try:
        app.update()
        assert app.bundle is not None
        assert app.bundle.fleet.total_servers == 2
        assert app.bundle.fleet.total_alerts == 2

        for page_id in (
            "servers",
            "analytics",
            "forecasts",
            "alerts",
            "whatif",
            "demo",
            "import",
            "rules",
            "reports",
            "dashboard",
        ):
            app.show_page(page_id)
            app.update()
            assert app.current_page == page_id

        # Explainable Alert Inspector in Alert Center
        first_iid = app.alerts_table.tree.get_children("")[0]
        app._on_alert_row_selected(first_iid)
        explain_text = app.alert_explain_box.get("1.0", "end")
        assert "Suggested action:" in explain_text

        # What-If Simulation & Live Demo in GUI
        app._refresh_whatif()
        assert "Simulated estimated days until full: 10.0d" in app.whatif_result_box.get("1.0", "end")
        app._step_demo_once()
        assert app.demo_simulator.step_count == 1
        app._reset_demo()
        assert app.demo_simulator.step_count == 0

        # Render all 6 chart types in Dark and Light themes
        for ct in CHART_TYPES:
            app.chart_type_var.set(ct)
            app._refresh_analytics_chart()
        app.set_theme("Light")
        app.update()
        assert app.appearance_mode == "Light"
        assert app.theme_switch.get() == "Light"
        app.set_theme("Dark")
        app.update()
        assert app.appearance_mode == "Dark"
        assert app.theme_switch.get() == "Dark"

        # Filter alerts in Alert Center
        app.alert_search_entry.insert(0, "db-01")
        app._refresh_alerts_table()
        assert len(app.alerts_table.tree.get_children("")) == 1
        app._clear_alert_filters()
        assert len(app.alerts_table.tree.get_children("")) == 2

        # Edit/add rule via GUI editor and save back to JSON
        app.rule_id_entry.insert(0, "inode-skew")
        app.rule_type_var.set("inode_divergence")
        app.rule_thresh_entry.insert(0, "10")
        app._save_rule_in_memory()
        app._persist_rules_json()

        saved_rules = json.loads(rules_file.read_text(encoding="utf-8"))
        assert len(saved_rules) == 2

        # Invalid CSV load handled cleanly without crash
        bad_csv = tmp_path / "bad.csv"
        bad_csv.write_text("bad,header\n", encoding="utf-8")
        assert app.load_data(bad_csv, rules_file, notify_error=False) is False
    finally:
        app.destroy()


def test_charts_render_cleanly_on_empty_dataset() -> None:
    fig = Figure()
    for ct in CHART_TYPES:
        render_chart(fig, ct, {}, None, get_palette("Dark"))
    assert len(fig.axes) == 1

