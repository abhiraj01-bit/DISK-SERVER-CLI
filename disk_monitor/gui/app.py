"""Modern Enterprise Desktop GUI for Server Disk Capacity Monitor."""

from __future__ import annotations

import argparse
import math
import tkinter as tk
from datetime import date, datetime
from pathlib import Path
from tkinter import filedialog, messagebox
from typing import Any

import customtkinter as ctk
import pandas as pd
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg, NavigationToolbar2Tk
from matplotlib.figure import Figure

from disk_monitor.analytics import (
    AnalyticsBundle,
    DEFAULT_ANOMALY_Z_THRESHOLD,
    build_analytics_bundle,
    compute_host_series,
)
from disk_monitor.csv_loader import load_snapshots
from disk_monitor.explanations import explain_alert, format_alert_explanation_text
from disk_monitor.gui.charts import CHART_TYPES, render_chart
from disk_monitor.gui.theme import ThemePalette, get_palette
from disk_monitor.gui.widgets import KPICard, SortableTreeTable, ToolTip
from disk_monitor.models import (
    Alert,
    HealthStatus,
    HostSummary,
    MonitorError,
    Rule,
    RuleType,
    Severity,
    Snapshot,
    TriggerMode,
)
from disk_monitor.report_generator import export_report
from disk_monitor.rules_loader import load_rules, rule_to_dict, save_rules, validate_rule_payload
from disk_monitor.simulation import DemoScenario, LiveDemoSimulator, run_what_if_simulation

DEFAULT_EXAMPLE_CSV = Path("examples/disk_usage.csv")
DEFAULT_EXAMPLE_RULES = Path("examples/rules.json")


def _fmt_days(days: float | None) -> str:
    if days is None:
        return "N/A"
    if math.isinf(days):
        return "Stable"
    return f"{days:.1f}d"


def _fmt_growth(growth: float | None) -> str:
    if growth is None:
        return "N/A"
    return f"{growth:+.2f} GB/d"


class ServerDetailDialog(ctk.CTkToplevel):
    """Detailed drill-down window for a single monitored server."""

    def __init__(
        self,
        master: Any,
        summary: HostSummary,
        snapshots: list[Snapshot],
        bundle: AnalyticsBundle,
        palette: ThemePalette,
    ) -> None:
        super().__init__(master)
        self.title(f"Server Details - {summary.host}")
        self.geometry("920x620")
        self.minsize(760, 500)
        self.configure(fg_color=palette.bg_app)
        self.transient(master)

        pred = summary.predicted_full_date.isoformat() if summary.predicted_full_date else "N/A"
        header = ctk.CTkFrame(self, fg_color=palette.bg_card, border_width=1, border_color=palette.border)
        header.pack(fill="x", padx=16, pady=(14, 8))

        ctk.CTkLabel(
            header,
            text=f"{summary.host}   [{summary.health.value}]",
            font=ctk.CTkFont(size=17, weight="bold"),
            text_color=palette.text_primary,
        ).pack(anchor="w", padx=14, pady=(10, 4))

        ctk.CTkLabel(
            header,
            text=(
                f"Actual Latest ({summary.latest_date.isoformat()}): "
                f"{summary.used_gb:.1f} / {summary.total_gb:.1f} GB ({summary.utilization_pct:.1f}%) | "
                f"Free: {summary.free_gb:.1f} GB | Inodes: {summary.inode_pct:.1f}%\n"
                f"Estimated Forecast (linear avg): Avg Growth {_fmt_growth(summary.average_daily_growth_gb)} | "
                f"Est. Days Remaining: {_fmt_days(summary.estimated_days_to_full)} | "
                f"Predicted Full Date: {pred} | Active Alerts: {summary.active_alerts_count}"
            ),
            justify="left",
            text_color=palette.text_secondary,
            font=ctk.CTkFont(size=12),
        ).pack(anchor="w", padx=14, pady=(0, 10))

        ctk.CTkLabel(
            self,
            text="Historical Measurements & Daily Estimates",
            font=ctk.CTkFont(size=13, weight="bold"),
            text_color=palette.text_primary,
        ).pack(anchor="w", padx=16, pady=(4, 2))

        hist_table = SortableTreeTable(
            self,
            columns=[
                ("date", "Date", 100),
                ("used", "Used GB (Actual)", 120),
                ("total", "Total GB", 90),
                ("util", "Util %", 80),
                ("inode", "Inode %", 80),
                ("growth", "Daily Growth", 110),
                ("days", "Est. Days Left", 110),
            ],
            style_prefix=f"DetailHist{summary.host}",
        )
        hist_table.apply_palette(palette)
        hist_table.pack(fill="both", expand=True, padx=16, pady=(0, 8))

        for idx, pt in enumerate(compute_host_series(snapshots)):
            hist_table.insert_row(
                f"h_{idx}",
                (
                    pt.date.isoformat(),
                    f"{pt.used_gb:.1f}",
                    f"{pt.total_gb:.1f}",
                    f"{pt.utilization_pct:.1f}%",
                    f"{pt.inode_pct:.1f}%",
                    _fmt_growth(pt.daily_growth_gb),
                    _fmt_days(pt.estimated_days_to_full),
                ),
            )

        ctk.CTkLabel(
            self,
            text="Triggered Alerts for Host",
            font=ctk.CTkFont(size=13, weight="bold"),
            text_color=palette.text_primary,
        ).pack(anchor="w", padx=16, pady=(4, 2))

        alerts_table = SortableTreeTable(
            self,
            columns=[
                ("date", "Date", 100),
                ("rule", "Rule ID", 140),
                ("type", "Rule Type", 130),
                ("sev", "Severity", 90),
                ("msg", "Description", 360),
            ],
            style_prefix=f"DetailAlerts{summary.host}",
        )
        alerts_table.apply_palette(palette)
        alerts_table.pack(fill="both", expand=True, padx=16, pady=(0, 10))

        host_alerts = [a for a in bundle.alerts if a.host == summary.host]
        for idx, a in enumerate(host_alerts):
            alerts_table.insert_row(
                f"a_{idx}",
                (a.date.isoformat(), a.rule_id, a.rule_type.value, a.severity.value.upper(), a.message),
                tags=(a.severity.value,),
            )

        ctk.CTkButton(
            self,
            text="Close",
            width=110,
            command=self.destroy,
            fg_color=palette.accent,
            hover_color=palette.accent_hover,
        ).pack(anchor="e", padx=16, pady=(0, 14))


class DiskMonitorGUI(ctk.CTk):
    """Enterprise Desktop GUI built on the shared disk_monitor backend."""

    NAV_ITEMS: tuple[tuple[str, str], ...] = (
        ("dashboard", "Dashboard"),
        ("servers", "Servers"),
        ("analytics", "Analytics"),
        ("forecasts", "Anomalies & Forecasts"),
        ("alerts", "Alert Center"),
        ("whatif", "What-If Sim"),
        ("demo", "Live Demo"),
        ("import", "CSV & Rules Import"),
        ("rules", "Rule Management"),
        ("reports", "Reports"),
    )

    def __init__(
        self,
        csv_path: Path | None = None,
        rules_path: Path | None = None,
    ) -> None:
        super().__init__()
        self.appearance_mode = "Dark"
        ctk.set_appearance_mode(self.appearance_mode)
        self.palette: ThemePalette = get_palette(self.appearance_mode)

        self.title("Server Disk Capacity Monitor")
        self.geometry("1280x820")
        self.minsize(1040, 680)

        if csv_path is None and DEFAULT_EXAMPLE_CSV.exists():
            csv_path = DEFAULT_EXAMPLE_CSV
        if rules_path is None and DEFAULT_EXAMPLE_RULES.exists():
            rules_path = DEFAULT_EXAMPLE_RULES

        self.csv_path: Path | None = csv_path
        self.rules_path: Path | None = rules_path
        self.snapshots_by_host: dict[str, list[Snapshot]] = {}
        self.rules: list[Rule] = []
        self.bundle: AnalyticsBundle | None = None
        self.z_threshold: float = DEFAULT_ANOMALY_Z_THRESHOLD
        self._alerts_by_iid: dict[str, Alert] = {}
        self.demo_simulator = LiveDemoSimulator()
        self._demo_after_id: str | None = None
        self._demo_running: bool = False
        self.current_page: str = "dashboard"
        self.nav_buttons: dict[str, ctk.CTkButton] = {}
        self.pages: dict[str, ctk.CTkFrame] = {}

        self._build_shell()
        self._build_dashboard_page()
        self._build_servers_page()
        self._build_analytics_page()
        self._build_forecasts_page()
        self._build_alerts_page()
        self._build_whatif_page()
        self._build_demo_page()
        self._build_import_page()
        self._build_rules_page()
        self._build_reports_page()

        self._apply_theme()
        self.show_page("dashboard")
        self.load_data(self.csv_path, self.rules_path, notify_error=False)
        self._refresh_whatif()
        self._refresh_demo_view()

    def _build_shell(self) -> None:
        self.grid_rowconfigure(1, weight=1)
        self.grid_columnconfigure(1, weight=1)

        # Sidebar
        self.sidebar = ctk.CTkFrame(self, width=215, corner_radius=0, border_width=1)
        self.sidebar.grid(row=0, column=0, rowspan=2, sticky="nsew")
        self.sidebar.grid_propagate(False)

        self.brand_label = ctk.CTkLabel(
            self.sidebar,
            text="DISK MONITOR",
            font=ctk.CTkFont(size=16, weight="bold"),
            anchor="w",
        )
        self.brand_label.pack(fill="x", padx=18, pady=(18, 2))

        self.subbrand_label = ctk.CTkLabel(
            self.sidebar,
            text="Capacity & Forecast Console",
            font=ctk.CTkFont(size=11),
            anchor="w",
        )
        self.subbrand_label.pack(fill="x", padx=18, pady=(0, 16))

        for page_id, label in self.NAV_ITEMS:
            btn = ctk.CTkButton(
                self.sidebar,
                text=label,
                anchor="w",
                height=36,
                corner_radius=6,
                command=lambda p=page_id: self.show_page(p),
            )
            btn.pack(fill="x", padx=12, pady=3)
            self.nav_buttons[page_id] = btn

        spacer = ctk.CTkFrame(self.sidebar, fg_color="transparent")
        spacer.pack(fill="both", expand=True)

        self.theme_btn = ctk.CTkButton(
            self.sidebar,
            text="Switch to Light Mode",
            height=32,
            command=self.toggle_theme,
        )
        self.theme_btn.pack(fill="x", padx=12, pady=(4, 14))
        ToolTip(self.theme_btn, "Toggle between Graphite Dark and Warm-Light themes")

        # Top header bar
        self.topbar = ctk.CTkFrame(self, height=52, corner_radius=0, border_width=1)
        self.topbar.grid(row=0, column=1, sticky="ew")
        self.topbar.grid_columnconfigure(0, weight=1)

        self.page_title_label = ctk.CTkLabel(
            self.topbar,
            text="Dashboard",
            font=ctk.CTkFont(size=16, weight="bold"),
            anchor="w",
        )
        self.page_title_label.grid(row=0, column=0, padx=18, pady=(8, 0), sticky="w")

        self.source_status_label = ctk.CTkLabel(
            self.topbar,
            text="No dataset loaded",
            font=ctk.CTkFont(size=11),
            anchor="w",
        )
        self.source_status_label.grid(row=1, column=0, padx=18, pady=(0, 8), sticky="w")

        top_actions = ctk.CTkFrame(self.topbar, fg_color="transparent")
        top_actions.grid(row=0, column=1, rowspan=2, padx=16, pady=8, sticky="e")

        self.theme_switch = ctk.CTkSegmentedButton(
            top_actions,
            values=["Dark", "Light"],
            command=self.set_theme,
            width=120,
            height=30,
        )
        self.theme_switch.set(self.appearance_mode)
        self.theme_switch.pack(side="left", padx=(0, 8))

        self.home_btn = ctk.CTkButton(
            top_actions,
            text="Dashboard",
            width=96,
            height=30,
            command=lambda: self.show_page("dashboard"),
        )
        self.home_btn.pack(side="left", padx=(0, 8))
        ToolTip(self.home_btn, "Return to main Dashboard")

        self.reload_btn = ctk.CTkButton(
            top_actions,
            text="Reload Data",
            width=104,
            height=30,
            command=lambda: self.load_data(self.csv_path, self.rules_path, notify_error=True),
        )
        self.reload_btn.pack(side="left")
        ToolTip(self.reload_btn, "Reload current CSV snapshots and JSON rules from disk")

        # Main content container
        self.content_area = ctk.CTkFrame(self, corner_radius=0)
        self.content_area.grid(row=1, column=1, sticky="nsew")
        self.content_area.grid_rowconfigure(0, weight=1)
        self.content_area.grid_columnconfigure(0, weight=1)

    def _create_page(self, name: str) -> ctk.CTkFrame:
        frame = ctk.CTkFrame(self.content_area, fg_color="transparent")
        frame.grid(row=0, column=0, sticky="nsew", padx=16, pady=14)
        self.pages[name] = frame
        return frame

    # --- Page A: Dashboard ---
    def _build_dashboard_page(self) -> None:
        page = self._create_page("dashboard")
        page.grid_rowconfigure(1, weight=1)
        page.grid_columnconfigure(0, weight=1)
        page.grid_columnconfigure(1, weight=1)

        kpi_grid = ctk.CTkFrame(page, fg_color="transparent")
        kpi_grid.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 12))
        for col in range(4):
            kpi_grid.grid_columnconfigure(col, weight=1)

        card_specs = [
            ("total_servers", "TOTAL SERVERS", "Total distinct hosts in CSV"),
            ("healthy", "HEALTHY", "Servers below warning thresholds"),
            ("warning", "WARNING", "Servers approaching capacity limits"),
            ("critical", "CRITICAL", "Servers requiring immediate action"),
            ("avg_util", "AVG UTILIZATION", "Mean disk usage percentage across fleet"),
            ("total_cap", "TOTAL STORAGE", "Aggregate provisioned capacity"),
            ("avail_cap", "AVAILABLE STORAGE", "Aggregate free disk capacity"),
            ("active_alerts", "ACTIVE ALERTS", "Currently active rule violations"),
        ]
        self.kpi_cards: dict[str, KPICard] = {}
        for idx, (key, title, tip) in enumerate(card_specs):
            card = KPICard(kpi_grid, title=title, tooltip=tip)
            card.grid(row=idx // 4, column=idx % 4, padx=5, pady=5, sticky="nsew")
            self.kpi_cards[key] = card

        # Bottom left: Servers at risk
        self.risk_panel = ctk.CTkFrame(page, corner_radius=6, border_width=1)
        self.risk_panel.grid(row=1, column=0, sticky="nsew", padx=(0, 6))
        self.risk_panel.grid_rowconfigure(1, weight=1)
        self.risk_panel.grid_columnconfigure(0, weight=1)

        self.risk_title = ctk.CTkLabel(
            self.risk_panel,
            text="Servers Requiring Attention",
            font=ctk.CTkFont(size=13, weight="bold"),
            anchor="w",
        )
        self.risk_title.grid(row=0, column=0, padx=12, pady=(10, 6), sticky="w")

        self.risk_table = SortableTreeTable(
            self.risk_panel,
            columns=[
                ("host", "Hostname", 120),
                ("health", "Status", 80),
                ("util", "Util %", 75),
                ("days", "Est. Days", 85),
                ("alerts", "Active", 65),
            ],
            on_select=self._open_server_detail_by_host,
            style_prefix="DashRisk",
        )
        self.risk_table.grid(row=1, column=0, sticky="nsew", padx=10, pady=(0, 10))

        # Bottom right: Overview chart
        self.dash_chart_panel = ctk.CTkFrame(page, corner_radius=6, border_width=1)
        self.dash_chart_panel.grid(row=1, column=1, sticky="nsew", padx=(6, 0))
        self.dash_chart_panel.grid_rowconfigure(0, weight=1)
        self.dash_chart_panel.grid_columnconfigure(0, weight=1)

        self.dash_fig = Figure(figsize=(5.2, 3.6), dpi=100)
        self.dash_canvas = FigureCanvasTkAgg(self.dash_fig, master=self.dash_chart_panel)
        self.dash_canvas.get_tk_widget().grid(row=0, column=0, sticky="nsew", padx=8, pady=8)

    # --- Page B: Server Monitoring ---
    def _build_servers_page(self) -> None:
        page = self._create_page("servers")
        page.grid_rowconfigure(1, weight=1)
        page.grid_columnconfigure(0, weight=1)

        hint = ctk.CTkLabel(
            page,
            text="Click any server row to open detailed historical measurements, linear capacity forecasts, and host alerts.",
            font=ctk.CTkFont(size=12),
            anchor="w",
        )
        hint.grid(row=0, column=0, sticky="w", pady=(0, 8))
        self._servers_hint = hint

        self.servers_table = SortableTreeTable(
            page,
            columns=[
                ("host", "Hostname", 130),
                ("used", "Disk Usage", 105),
                ("total", "Total Capacity", 110),
                ("util", "Utilization %", 105),
                ("inode", "Inode %", 90),
                ("growth", "Daily Growth", 115),
                ("days", "Est. Days Full", 115),
                ("health", "Health Status", 100),
            ],
            on_select=self._open_server_detail_by_host,
            style_prefix="ServersMain",
        )
        self.servers_table.grid(row=1, column=0, sticky="nsew")

    # --- Page C: Analytics ---
    def _build_analytics_page(self) -> None:
        page = self._create_page("analytics")
        page.grid_rowconfigure(1, weight=1)
        page.grid_columnconfigure(0, weight=1)

        ctrl = ctk.CTkFrame(page, corner_radius=6, border_width=1)
        ctrl.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        self._analytics_ctrl = ctrl

        ctk.CTkLabel(ctrl, text="Chart:").pack(side="left", padx=(10, 4), pady=8)
        self.chart_type_var = ctk.StringVar(value=CHART_TYPES[0])
        self.chart_menu = ctk.CTkOptionMenu(
            ctrl,
            values=list(CHART_TYPES),
            variable=self.chart_type_var,
            width=230,
            command=lambda _v: self._refresh_analytics_chart(),
        )
        self.chart_menu.pack(side="left", padx=4, pady=8)

        ctk.CTkLabel(ctrl, text="Host:").pack(side="left", padx=(10, 4), pady=8)
        self.chart_host_var = ctk.StringVar(value="All Hosts")
        self.chart_host_menu = ctk.CTkOptionMenu(
            ctrl,
            values=["All Hosts"],
            variable=self.chart_host_var,
            width=130,
            command=lambda _v: self._refresh_analytics_chart(),
        )
        self.chart_host_menu.pack(side="left", padx=4, pady=8)

        ctk.CTkLabel(ctrl, text="From:").pack(side="left", padx=(10, 4), pady=8)
        self.chart_start_entry = ctk.CTkEntry(ctrl, width=100, placeholder_text="YYYY-MM-DD")
        self.chart_start_entry.pack(side="left", padx=4, pady=8)

        ctk.CTkLabel(ctrl, text="To:").pack(side="left", padx=(8, 4), pady=8)
        self.chart_end_entry = ctk.CTkEntry(ctrl, width=100, placeholder_text="YYYY-MM-DD")
        self.chart_end_entry.pack(side="left", padx=4, pady=8)

        self.chart_apply_btn = ctk.CTkButton(
            ctrl,
            text="Apply",
            width=72,
            command=self._refresh_analytics_chart,
        )
        self.chart_apply_btn.pack(side="left", padx=6, pady=8)

        self.chart_reset_btn = ctk.CTkButton(
            ctrl,
            text="Reset",
            width=72,
            command=self._reset_chart_filters,
        )
        self.chart_reset_btn.pack(side="left", padx=(2, 10), pady=8)

        self.analytics_chart_frame = ctk.CTkFrame(page, corner_radius=6, border_width=1)
        self.analytics_chart_frame.grid(row=1, column=0, sticky="nsew")
        self.analytics_chart_frame.grid_rowconfigure(0, weight=1)
        self.analytics_chart_frame.grid_columnconfigure(0, weight=1)

        self.analytics_fig = Figure(figsize=(8.0, 5.0), dpi=100)
        self.analytics_canvas = FigureCanvasTkAgg(self.analytics_fig, master=self.analytics_chart_frame)
        self.analytics_canvas.get_tk_widget().grid(row=0, column=0, sticky="nsew", padx=8, pady=(8, 0))

        self._analytics_toolbar_frame = tk.Frame(self.analytics_chart_frame)
        self._analytics_toolbar_frame.grid(row=1, column=0, sticky="ew", padx=8, pady=(0, 6))
        self.analytics_toolbar = NavigationToolbar2Tk(self.analytics_canvas, self._analytics_toolbar_frame)
        self.analytics_toolbar.update()

    # --- Page D: Alert Center (with 7-point Alert Explanation inspector) ---
    def _build_alerts_page(self) -> None:
        page = self._create_page("alerts")
        page.grid_rowconfigure(1, weight=3)
        page.grid_rowconfigure(2, weight=2)
        page.grid_columnconfigure(0, weight=1)

        bar = ctk.CTkFrame(page, corner_radius=6, border_width=1)
        bar.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        self._alerts_bar = bar

        self.alert_search_entry = ctk.CTkEntry(bar, width=220, placeholder_text="Search alert ID, host, text...")
        self.alert_search_entry.pack(side="left", padx=(10, 6), pady=8)
        self.alert_search_entry.bind("<KeyRelease>", lambda _e: self._refresh_alerts_table())

        self.alert_host_var = ctk.StringVar(value="All Hosts")
        self.alert_host_menu = ctk.CTkOptionMenu(
            bar,
            values=["All Hosts"],
            variable=self.alert_host_var,
            width=130,
            command=lambda _v: self._refresh_alerts_table(),
        )
        self.alert_host_menu.pack(side="left", padx=4, pady=8)

        self.alert_sev_var = ctk.StringVar(value="All Severities")
        self.alert_sev_menu = ctk.CTkOptionMenu(
            bar,
            values=["All Severities", "critical", "warning", "info"],
            variable=self.alert_sev_var,
            width=130,
            command=lambda _v: self._refresh_alerts_table(),
        )
        self.alert_sev_menu.pack(side="left", padx=4, pady=8)

        self.alert_type_var = ctk.StringVar(value="All Rule Types")
        self.alert_type_menu = ctk.CTkOptionMenu(
            bar,
            values=["All Rule Types", *[rt.value for rt in RuleType]],
            variable=self.alert_type_var,
            width=155,
            command=lambda _v: self._refresh_alerts_table(),
        )
        self.alert_type_menu.pack(side="left", padx=4, pady=8)

        ctk.CTkButton(bar, text="Clear", width=70, command=self._clear_alert_filters).pack(
            side="left", padx=(6, 10), pady=8
        )

        self.alerts_table = SortableTreeTable(
            page,
            columns=[
                ("id", "Alert ID", 140),
                ("host", "Host", 110),
                ("date", "Date", 100),
                ("type", "Rule Type", 130),
                ("severity", "Severity", 90),
                ("desc", "Alert Description", 400),
            ],
            on_select=self._on_alert_row_selected,
            style_prefix="AlertsMain",
        )
        self.alerts_table.grid(row=1, column=0, sticky="nsew", pady=(0, 8))

        self.alert_explain_panel = ctk.CTkFrame(page, corner_radius=6, border_width=1)
        self.alert_explain_panel.grid(row=2, column=0, sticky="nsew")
        self.alert_explain_panel.grid_rowconfigure(1, weight=1)
        self.alert_explain_panel.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            self.alert_explain_panel,
            text="Explainable Alert Inspector (Click any alert row above)",
            font=ctk.CTkFont(size=12, weight="bold"),
            anchor="w",
        ).grid(row=0, column=0, padx=12, pady=(8, 4), sticky="w")

        self.alert_explain_box = ctk.CTkTextbox(
            self.alert_explain_panel,
            font=ctk.CTkFont(family="Consolas", size=11),
            height=135,
        )
        self.alert_explain_box.grid(row=1, column=0, sticky="nsew", padx=12, pady=(0, 10))
        self.alert_explain_box.insert("1.0", "Select an alert above to inspect why it triggered and suggested action.")
        self.alert_explain_box.configure(state="disabled")

    # --- Page C2: Anomalies & Forecasts ---
    def _build_forecasts_page(self) -> None:
        page = self._create_page("forecasts")
        page.grid_rowconfigure(1, weight=1)
        page.grid_rowconfigure(3, weight=1)
        page.grid_columnconfigure(0, weight=1)

        ctrl = ctk.CTkFrame(page, corner_radius=6, border_width=1)
        ctrl.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        self._forecast_ctrl = ctrl

        ctk.CTkLabel(ctrl, text="Anomaly Z-Score Threshold:").pack(side="left", padx=(12, 6), pady=8)
        self.z_threshold_entry = ctk.CTkEntry(ctrl, width=70)
        self.z_threshold_entry.insert(0, f"{self.z_threshold:.1f}")
        self.z_threshold_entry.pack(side="left", padx=(0, 6), pady=8)
        ToolTip(self.z_threshold_entry, "Flag daily growth spikes with Z-score above this threshold (default 2.0)")

        ctk.CTkButton(ctrl, text="Apply Z-Threshold", width=130, command=self._apply_z_threshold).pack(
            side="left", padx=(0, 12), pady=8
        )
        self._forecast_note_lbl = ctk.CTkLabel(
            ctrl,
            text="Statistical Z-score anomalies and linear 7/15/30-day estimates (separate from assessment rules; estimates are not guarantees).",
            anchor="w",
        )
        self._forecast_note_lbl.pack(side="left", padx=6, pady=8)

        self.anomaly_table = SortableTreeTable(
            page,
            columns=[
                ("date", "Date / Status", 120),
                ("host", "Host", 110),
                ("actual", "Actual Growth", 115),
                ("mean", "Hist. Moving Avg", 125),
                ("std", "Std Dev", 90),
                ("z", "Z-Score", 85),
                ("reason", "Statistical Analysis / Baseline Note", 420),
            ],
            style_prefix="AnomalyMain",
        )
        self.anomaly_table.grid(row=1, column=0, sticky="nsew", pady=(0, 8))

        self._forecast_hdr = ctk.CTkLabel(
            page,
            text="Predictive Capacity Forecasts (7-Day, 15-Day, 30-Day Estimates — Average Positive Growth)",
            font=ctk.CTkFont(size=12, weight="bold"),
            anchor="w",
        )
        self._forecast_hdr.grid(row=2, column=0, sticky="w", pady=(2, 4))

        self.forecast_table = SortableTreeTable(
            page,
            columns=[
                ("host", "Host", 110),
                ("cap", "Used / Total", 125),
                ("util", "Current Util", 90),
                ("growth", "Pos Avg Growth", 115),
                ("days", "Est. Days Full", 105),
                ("date", "Est. Full Date", 105),
                ("d7", "7d Est.", 80),
                ("d15", "15d Est.", 80),
                ("d30", "30d Est.", 80),
                ("status", "Forecast Status", 180),
            ],
            style_prefix="ForecastMain",
        )
        self.forecast_table.grid(row=3, column=0, sticky="nsew")

    # --- Page F1: What-If Simulation ---
    def _build_whatif_page(self) -> None:
        page = self._create_page("whatif")
        page.grid_rowconfigure(2, weight=1)
        page.grid_columnconfigure(0, weight=1)

        self.whatif_banner = ctk.CTkFrame(page, corner_radius=6, border_width=1)
        self.whatif_banner.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        self._whatif_banner_lbl = ctk.CTkLabel(
            self.whatif_banner,
            text="SIMULATED WHAT-IF CALCULATOR — Operates strictly on temporary values (original CSV and JSON rules are never modified).",
            font=ctk.CTkFont(size=12, weight="bold"),
            anchor="w",
        )
        self._whatif_banner_lbl.pack(fill="x", padx=12, pady=8)

        form = ctk.CTkFrame(page, corner_radius=6, border_width=1)
        form.grid(row=1, column=0, sticky="ew", pady=(0, 8))
        self.whatif_form = form

        ctk.CTkLabel(form, text="Pre-fill from Host:").grid(row=0, column=0, padx=12, pady=(10, 6), sticky="w")
        self.whatif_host_var = ctk.StringVar(value="Custom Example (800/1000 GB)")
        self.whatif_host_menu = ctk.CTkOptionMenu(
            form,
            values=["Custom Example (800/1000 GB)"],
            variable=self.whatif_host_var,
            width=220,
            command=self._prefill_whatif_from_host,
        )
        self.whatif_host_menu.grid(row=0, column=1, columnspan=2, padx=6, pady=(10, 6), sticky="w")

        self.whatif_orig_used = ctk.CTkEntry(form, width=110)
        self.whatif_orig_total = ctk.CTkEntry(form, width=110)
        self.whatif_orig_growth = ctk.CTkEntry(form, width=110)
        self.whatif_sim_used = ctk.CTkEntry(form, width=110)
        self.whatif_sim_total = ctk.CTkEntry(form, width=110)
        self.whatif_sim_growth = ctk.CTkEntry(form, width=110)
        self.whatif_extra_growth = ctk.CTkEntry(form, width=110)

        for entry, default in (
            (self.whatif_orig_used, "800"),
            (self.whatif_orig_total, "1000"),
            (self.whatif_orig_growth, "10"),
            (self.whatif_sim_used, "800"),
            (self.whatif_sim_total, "1000"),
            (self.whatif_sim_growth, "20"),
            (self.whatif_extra_growth, "0"),
        ):
            entry.insert(0, default)
            entry.bind("<KeyRelease>", lambda _e: self._refresh_whatif())

        row1 = [
            ("Original Used (GB):", self.whatif_orig_used),
            ("Original Total (GB):", self.whatif_orig_total),
            ("Original Growth (GB/d):", self.whatif_orig_growth),
        ]
        row2 = [
            ("Simulated Used (GB):", self.whatif_sim_used),
            ("Simulated Total (GB):", self.whatif_sim_total),
            ("Simulated Growth (GB/d):", self.whatif_sim_growth),
        ]
        for col_idx, (lbl, widget) in enumerate(row1):
            ctk.CTkLabel(form, text=lbl).grid(row=1, column=col_idx * 2, padx=(12, 4), pady=6, sticky="w")
            widget.grid(row=1, column=col_idx * 2 + 1, padx=(0, 12), pady=6, sticky="w")
        for col_idx, (lbl, widget) in enumerate(row2):
            ctk.CTkLabel(form, text=lbl).grid(row=2, column=col_idx * 2, padx=(12, 4), pady=6, sticky="w")
            widget.grid(row=2, column=col_idx * 2 + 1, padx=(0, 12), pady=6, sticky="w")

        ctk.CTkLabel(form, text="Extra +Growth (GB/d):").grid(row=3, column=0, padx=(12, 4), pady=(6, 10), sticky="w")
        self.whatif_extra_growth.grid(row=3, column=1, padx=(0, 12), pady=(6, 10), sticky="w")
        ctk.CTkButton(form, text="Recalculate", width=110, command=self._refresh_whatif).grid(
            row=3, column=2, padx=6, pady=(6, 10), sticky="w"
        )

        self.whatif_result_panel = ctk.CTkFrame(page, corner_radius=6, border_width=1)
        self.whatif_result_panel.grid(row=2, column=0, sticky="nsew")
        self.whatif_result_panel.grid_rowconfigure(0, weight=1)
        self.whatif_result_panel.grid_columnconfigure(0, weight=1)

        self.whatif_result_box = ctk.CTkTextbox(
            self.whatif_result_panel,
            font=ctk.CTkFont(family="Consolas", size=12),
        )
        self.whatif_result_box.grid(row=0, column=0, sticky="nsew", padx=12, pady=12)
        self.whatif_result_box.configure(state="disabled")

    # --- Page F2: Live Demo Mode ---
    def _build_demo_page(self) -> None:
        page = self._create_page("demo")
        page.grid_rowconfigure(2, weight=3)
        page.grid_rowconfigure(3, weight=2)
        page.grid_columnconfigure(0, weight=1)

        self.demo_banner = ctk.CTkFrame(page, corner_radius=6, border_width=1)
        self.demo_banner.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        self._demo_banner_lbl = ctk.CTkLabel(
            self.demo_banner,
            text="SIMULATED DEMO MODE — Synthetic fleet telemetry for interviews/walkthroughs (NOT live server data).",
            font=ctk.CTkFont(size=12, weight="bold"),
            anchor="w",
        )
        self._demo_banner_lbl.pack(fill="x", padx=12, pady=8)

        ctrl = ctk.CTkFrame(page, corner_radius=6, border_width=1)
        ctrl.grid(row=1, column=0, sticky="ew", pady=(0, 8))
        self.demo_ctrl = ctrl

        ctk.CTkLabel(ctrl, text="Scenario:").pack(side="left", padx=(10, 4), pady=8)
        self.demo_scenario_var = ctk.StringVar(value=DemoScenario.NORMAL.value)
        self.demo_scenario_menu = ctk.CTkOptionMenu(
            ctrl,
            values=[s.value for s in DemoScenario],
            variable=self.demo_scenario_var,
            width=205,
            command=self._on_demo_scenario_selected,
        )
        self.demo_scenario_menu.pack(side="left", padx=4, pady=8)

        ctk.CTkLabel(ctrl, text="Interval:").pack(side="left", padx=(8, 4), pady=8)
        self.demo_interval_var = ctk.StringVar(value="1.5s")
        self.demo_interval_menu = ctk.CTkOptionMenu(
            ctrl,
            values=["1.0s", "1.5s", "2.0s", "3.0s"],
            variable=self.demo_interval_var,
            width=85,
        )
        self.demo_interval_menu.pack(side="left", padx=4, pady=8)

        ctk.CTkButton(ctrl, text="Start", width=75, command=self._start_demo).pack(side="left", padx=4, pady=8)
        ctk.CTkButton(ctrl, text="Pause", width=75, command=self._pause_demo).pack(side="left", padx=4, pady=8)
        ctk.CTkButton(ctrl, text="Resume", width=80, command=self._start_demo).pack(side="left", padx=4, pady=8)
        ctk.CTkButton(ctrl, text="Step +1d", width=85, command=self._step_demo_once).pack(side="left", padx=4, pady=8)
        ctk.CTkButton(ctrl, text="Reset", width=75, command=self._reset_demo).pack(side="left", padx=4, pady=8)

        self.demo_summary_lbl = ctk.CTkLabel(ctrl, text="", anchor="w")
        self.demo_summary_lbl.pack(side="left", padx=10, pady=8)

        self.demo_servers_table = SortableTreeTable(
            page,
            columns=[
                ("host", "Simulated Host", 130),
                ("used", "Used / Total", 130),
                ("util", "Util %", 80),
                ("inode", "Inode %", 80),
                ("growth", "Daily Growth", 110),
                ("days", "Est. Days Full", 105),
                ("health", "Health", 90),
            ],
            style_prefix="DemoServers",
        )
        self.demo_servers_table.grid(row=2, column=0, sticky="nsew", pady=(0, 8))

        self.demo_feed_panel = ctk.CTkFrame(page, corner_radius=6, border_width=1)
        self.demo_feed_panel.grid(row=3, column=0, sticky="nsew")
        self.demo_feed_panel.grid_rowconfigure(1, weight=1)
        self.demo_feed_panel.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(
            self.demo_feed_panel,
            text="[SIMULATED] Live Alerts, Z-Score Anomalies & Capacity Forecasts",
            font=ctk.CTkFont(size=12, weight="bold"),
            anchor="w",
        ).grid(row=0, column=0, padx=12, pady=(8, 4), sticky="w")
        self.demo_feed_box = ctk.CTkTextbox(
            self.demo_feed_panel,
            font=ctk.CTkFont(family="Consolas", size=11),
            height=140,
        )
        self.demo_feed_box.grid(row=1, column=0, sticky="nsew", padx=12, pady=(0, 10))
        self.demo_feed_box.configure(state="disabled")

    # --- Page E: CSV & Rules Import ---
    def _build_import_page(self) -> None:
        page = self._create_page("import")
        page.grid_rowconfigure(1, weight=1)
        page.grid_columnconfigure(0, weight=1)

        form = ctk.CTkFrame(page, corner_radius=6, border_width=1)
        form.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        form.grid_columnconfigure(1, weight=1)
        self._import_form = form

        ctk.CTkLabel(
            form,
            text="1. Select a CSV snapshot file (date, host, used_gb, total_gb, inode_pct) and a JSON rules file.",
            anchor="w",
        ).grid(row=0, column=0, columnspan=3, padx=12, pady=(10, 8), sticky="w")

        ctk.CTkLabel(form, text="CSV Snapshots:").grid(row=1, column=0, padx=12, pady=6, sticky="w")
        self.import_csv_entry = ctk.CTkEntry(form, placeholder_text="Select disk_usage.csv")
        self.import_csv_entry.grid(row=1, column=1, padx=6, pady=6, sticky="ew")
        if self.csv_path:
            self.import_csv_entry.insert(0, str(self.csv_path))
        ctk.CTkButton(form, text="Browse CSV...", width=115, command=self._browse_csv).grid(
            row=1, column=2, padx=12, pady=6
        )

        ctk.CTkLabel(form, text="Rules JSON:").grid(row=2, column=0, padx=12, pady=6, sticky="w")
        self.import_rules_entry = ctk.CTkEntry(form, placeholder_text="Select rules.json")
        self.import_rules_entry.grid(row=2, column=1, padx=6, pady=6, sticky="ew")
        if self.rules_path:
            self.import_rules_entry.insert(0, str(self.rules_path))
        ctk.CTkButton(form, text="Browse JSON...", width=115, command=self._browse_rules).grid(
            row=2, column=2, padx=12, pady=6
        )

        btns = ctk.CTkFrame(form, fg_color="transparent")
        btns.grid(row=3, column=0, columnspan=3, padx=12, pady=(6, 10), sticky="w")

        val_btn = ctk.CTkButton(btns, text="Validate & Preview", command=self._preview_import_files)
        val_btn.pack(side="left", padx=(0, 8))
        ToolTip(val_btn, "Validate CSV & JSON structure and preview records before applying")

        apply_btn = ctk.CTkButton(btns, text="Apply to Monitor", command=self._apply_import_files)
        apply_btn.pack(side="left")
        ToolTip(apply_btn, "Load validated files into the live monitoring dashboard")

        self.import_status_label = ctk.CTkLabel(btns, text="", anchor="w")
        self.import_status_label.pack(side="left", padx=14)

        self.import_preview_box = ctk.CTkTextbox(page, font=ctk.CTkFont(family="Consolas", size=12))
        self.import_preview_box.grid(row=1, column=0, sticky="nsew")
        self.import_preview_box.insert("1.0", "Select files and click 'Validate & Preview' to inspect data.")
        self.import_preview_box.configure(state="disabled")

    # --- Page F: Rule Management ---
    def _build_rules_page(self) -> None:
        page = self._create_page("rules")
        page.grid_rowconfigure(0, weight=1)
        page.grid_columnconfigure(0, weight=3)
        page.grid_columnconfigure(1, weight=2)

        self.rules_table = SortableTreeTable(
            page,
            columns=[
                ("id", "Rule ID", 120),
                ("type", "Type", 120),
                ("threshold", "Threshold", 80),
                ("mode", "Mode", 95),
                ("recovery", "Recovery", 75),
                ("streak", "Streak", 60),
                ("severity", "Severity", 75),
                ("enabled", "Enabled", 65),
            ],
            on_select=self._populate_rule_editor,
            style_prefix="RulesMain",
        )
        self.rules_table.grid(row=0, column=0, sticky="nsew", padx=(0, 10))

        self.rule_editor_panel = ctk.CTkFrame(page, corner_radius=6, border_width=1)
        self.rule_editor_panel.grid(row=0, column=1, sticky="nsew")
        self.rule_editor_panel.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            self.rule_editor_panel,
            text="Rule Editor",
            font=ctk.CTkFont(size=14, weight="bold"),
            anchor="w",
        ).grid(row=0, column=0, columnspan=2, padx=14, pady=(12, 8), sticky="w")

        self.rule_id_entry = ctk.CTkEntry(self.rule_editor_panel, placeholder_text="e.g. util-high")
        self.rule_type_var = ctk.StringVar(value=RuleType.UTILIZATION_PCT.value)
        self.rule_type_menu = ctk.CTkOptionMenu(
            self.rule_editor_panel,
            values=[rt.value for rt in RuleType],
            variable=self.rule_type_var,
        )
        self.rule_thresh_entry = ctk.CTkEntry(self.rule_editor_panel, placeholder_text="e.g. 80")
        self.rule_mode_var = ctk.StringVar(value=TriggerMode.ALWAYS.value)
        self.rule_mode_menu = ctk.CTkOptionMenu(
            self.rule_editor_panel,
            values=[tm.value for tm in TriggerMode],
            variable=self.rule_mode_var,
            command=lambda _v: self._sync_recovery_state(),
        )
        self.rule_recovery_entry = ctk.CTkEntry(self.rule_editor_panel, placeholder_text="Hysteresis only")
        self.rule_streak_entry = ctk.CTkEntry(self.rule_editor_panel, placeholder_text="1")
        self.rule_streak_entry.insert(0, "1")
        self.rule_sev_var = ctk.StringVar(value=Severity.WARNING.value)
        self.rule_sev_menu = ctk.CTkOptionMenu(
            self.rule_editor_panel,
            values=[s.value for s in Severity],
            variable=self.rule_sev_var,
        )
        self.rule_enabled_var = ctk.BooleanVar(value=True)
        self.rule_enabled_chk = ctk.CTkCheckBox(
            self.rule_editor_panel,
            text="Rule Enabled",
            variable=self.rule_enabled_var,
        )
        self.rule_desc_entry = ctk.CTkEntry(self.rule_editor_panel, placeholder_text="Optional description")

        fields: list[tuple[str, Any, str]] = [
            ("Rule ID:", self.rule_id_entry, "Unique identifier for this monitoring rule"),
            ("Rule Type:", self.rule_type_menu, "Metric formula evaluated against snapshots"),
            ("Threshold:", self.rule_thresh_entry, "Numeric trigger threshold"),
            ("Trigger Mode:", self.rule_mode_menu, "always, first_trigger, or hysteresis"),
            ("Recovery:", self.rule_recovery_entry, "Recovery threshold (required for hysteresis mode)"),
            ("Streak Days:", self.rule_streak_entry, "Consecutive breaching snapshots required (>= 1)"),
            ("Severity:", self.rule_sev_menu, "Alert severity label"),
            ("Description:", self.rule_desc_entry, "Human-readable description"),
        ]
        for row_idx, (label, widget, tip) in enumerate(fields, start=1):
            ctk.CTkLabel(self.rule_editor_panel, text=label, anchor="w").grid(
                row=row_idx, column=0, padx=(14, 6), pady=5, sticky="w"
            )
            widget.grid(row=row_idx, column=1, padx=(0, 14), pady=5, sticky="ew")
            ToolTip(widget, tip)

        self.rule_enabled_chk.grid(row=len(fields) + 1, column=1, padx=(0, 14), pady=6, sticky="w")

        btn_row = ctk.CTkFrame(self.rule_editor_panel, fg_color="transparent")
        btn_row.grid(row=len(fields) + 2, column=0, columnspan=2, padx=14, pady=(10, 6), sticky="ew")

        ctk.CTkButton(btn_row, text="Add / Update", width=110, command=self._save_rule_in_memory).pack(
            side="left", padx=(0, 6)
        )
        ctk.CTkButton(btn_row, text="Delete", width=80, command=self._delete_selected_rule).pack(
            side="left", padx=(0, 6)
        )
        ctk.CTkButton(btn_row, text="Save JSON", width=100, command=self._persist_rules_json).pack(
            side="left"
        )

        self.rule_feedback_label = ctk.CTkLabel(
            self.rule_editor_panel,
            text="",
            wraplength=320,
            justify="left",
            anchor="w",
        )
        self.rule_feedback_label.grid(
            row=len(fields) + 3, column=0, columnspan=2, padx=14, pady=(4, 12), sticky="w"
        )
        self._sync_recovery_state()

    # --- Page G: Reports ---
    def _build_reports_page(self) -> None:
        page = self._create_page("reports")
        panel = ctk.CTkFrame(page, corner_radius=6, border_width=1)
        panel.pack(fill="x", padx=4, pady=4)
        self._reports_panel = panel

        ctk.CTkLabel(
            panel,
            text="Export Monitoring Reports",
            font=ctk.CTkFont(size=15, weight="bold"),
            anchor="w",
        ).grid(row=0, column=0, columnspan=2, padx=16, pady=(14, 10), sticky="w")

        ctk.CTkLabel(panel, text="Report Content:", anchor="w").grid(
            row=1, column=0, padx=16, pady=8, sticky="w"
        )
        self.report_kind_var = ctk.StringVar(value="full")
        ctk.CTkOptionMenu(
            panel,
            values=["full", "alerts", "servers", "analytics", "forecasts"],
            variable=self.report_kind_var,
            width=220,
        ).grid(row=1, column=1, padx=8, pady=8, sticky="w")

        ctk.CTkLabel(panel, text="Output Format:", anchor="w").grid(
            row=2, column=0, padx=16, pady=8, sticky="w"
        )
        self.report_fmt_var = ctk.StringVar(value="csv")
        ctk.CTkOptionMenu(
            panel,
            values=["csv", "json", "pdf"],
            variable=self.report_fmt_var,
            width=220,
        ).grid(row=2, column=1, padx=8, pady=8, sticky="w")

        ctk.CTkButton(
            panel,
            text="Export Report...",
            width=160,
            command=self._export_report_dialog,
        ).grid(row=3, column=1, padx=8, pady=(10, 14), sticky="w")

        self.report_status_label = ctk.CTkLabel(panel, text="", anchor="w")
        self.report_status_label.grid(row=4, column=0, columnspan=2, padx=16, pady=(0, 14), sticky="w")

    # --- Navigation & Theme ---
    def show_page(self, name: str) -> None:
        self.current_page = name
        self.pages[name].tkraise()
        title_map = dict(self.NAV_ITEMS)
        self.page_title_label.configure(text=title_map.get(name, name.title()))
        self._style_nav_buttons()

    def set_theme(self, mode: str) -> None:
        """Switch GUI appearance between 'Dark' (Graphite) and 'Light' (Warm-Light)."""
        normalized = "Light" if mode.strip().lower() == "light" else "Dark"
        if normalized == self.appearance_mode:
            self.theme_switch.set(normalized)
            return
        self.appearance_mode = normalized
        ctk.set_appearance_mode(self.appearance_mode)
        self.palette = get_palette(self.appearance_mode)
        self.theme_switch.set(self.appearance_mode)
        self.theme_btn.configure(
            text="Switch to Dark Mode" if self.appearance_mode == "Light" else "Switch to Light Mode"
        )
        self._apply_theme()
        self._refresh_all_views()

    def toggle_theme(self) -> None:
        """Toggle between Dark and Light modes."""
        self.set_theme("Light" if self.appearance_mode == "Dark" else "Dark")

    def _toggle_theme(self) -> None:
        self.toggle_theme()

    def _style_nav_buttons(self) -> None:
        p = self.palette
        for page_id, btn in self.nav_buttons.items():
            if page_id == self.current_page:
                btn.configure(fg_color=p.bg_card, hover_color=p.bg_card_alt, text_color=p.accent)
            else:
                btn.configure(fg_color="transparent", hover_color=p.bg_card_alt, text_color=p.text_secondary)

    def _style_controls_recursive(self, widget: Any, p: ThemePalette) -> None:
        """Apply industrial theme tokens to CustomTkinter widgets to avoid default blue accents."""
        for child in widget.winfo_children():
            if isinstance(child, (KPICard, SortableTreeTable)):
                continue
            if isinstance(child, ctk.CTkButton) and child not in self.nav_buttons.values() and child not in (
                self.theme_btn,
                self.home_btn,
                self.reload_btn,
            ):
                child.configure(
                    fg_color=p.bg_card_alt,
                    hover_color=p.border,
                    text_color=p.text_primary,
                    border_width=1,
                    border_color=p.border,
                )
            elif isinstance(child, ctk.CTkOptionMenu):
                child.configure(
                    fg_color=p.bg_sidebar,
                    button_color=p.bg_card_alt,
                    button_hover_color=p.border,
                    text_color=p.text_primary,
                    dropdown_fg_color=p.bg_card,
                    dropdown_hover_color=p.bg_card_alt,
                    dropdown_text_color=p.text_primary,
                )
            elif isinstance(child, ctk.CTkEntry):
                child.configure(
                    fg_color=p.bg_app,
                    border_color=p.border,
                    text_color=p.text_primary,
                    placeholder_text_color=p.text_secondary,
                )
            elif isinstance(child, ctk.CTkCheckBox):
                child.configure(
                    fg_color=p.accent,
                    hover_color=p.accent_hover,
                    border_color=p.border,
                    text_color=p.text_primary,
                    checkmark_color=p.accent_fg,
                )
            elif isinstance(child, ctk.CTkTextbox):
                child.configure(
                    fg_color=p.bg_app,
                    border_color=p.border,
                    border_width=1,
                    text_color=p.text_primary,
                )
            elif isinstance(child, ctk.CTkLabel):
                # Preserve explicit semantic status colors if already set on feedback labels.
                if child not in (self.import_status_label, self.rule_feedback_label, self.report_status_label):
                    child.configure(text_color=p.text_primary)
            self._style_controls_recursive(child, p)

    def _apply_theme(self) -> None:
        p = self.palette
        self.configure(fg_color=p.bg_app)
        self.sidebar.configure(fg_color=p.bg_sidebar, border_color=p.border)
        self.topbar.configure(fg_color=p.bg_sidebar, border_color=p.border)
        self.content_area.configure(fg_color=p.bg_app)
        self.brand_label.configure(text_color=p.accent)
        self.subbrand_label.configure(text_color=p.text_secondary)
        self.page_title_label.configure(text_color=p.text_primary)
        self.source_status_label.configure(text_color=p.text_secondary)
        self.theme_btn.configure(fg_color=p.bg_card_alt, hover_color=p.border, text_color=p.text_primary)
        self.theme_switch.configure(
            fg_color=p.bg_card_alt,
            selected_color=p.accent,
            selected_hover_color=p.accent_hover,
            unselected_color=p.bg_card_alt,
            unselected_hover_color=p.border,
            text_color=p.text_primary,
        )
        self.home_btn.configure(fg_color=p.bg_card_alt, hover_color=p.border, text_color=p.text_primary)
        self.reload_btn.configure(fg_color=p.accent, hover_color=p.accent_hover, text_color=p.accent_fg)
        self._analytics_toolbar_frame.configure(bg=p.bg_card)
        self.analytics_toolbar.configure(background=p.bg_card)
        self._style_nav_buttons()

        for key, card in self.kpi_cards.items():
            color = None
            if key == "healthy":
                color = p.healthy
            elif key == "warning":
                color = p.warning
            elif key == "critical":
                color = p.critical
            card.apply_palette(p, default_value_color=color)

        for frame in (
            self.risk_panel,
            self.dash_chart_panel,
            self._analytics_ctrl,
            self.analytics_chart_frame,
            self._forecast_ctrl,
            self._alerts_bar,
            self.alert_explain_panel,
            self.whatif_banner,
            self.whatif_form,
            self.whatif_result_panel,
            self.demo_banner,
            self.demo_ctrl,
            self.demo_feed_panel,
            self._import_form,
            self.rule_editor_panel,
            self._reports_panel,
        ):
            frame.configure(fg_color=p.bg_card, border_color=p.border)

        for page in self.pages.values():
            self._style_controls_recursive(page, p)

        for banner_lbl in (self._whatif_banner_lbl, self._demo_banner_lbl):
            banner_lbl.configure(text_color=p.warning)

        for lbl in (self.risk_title, self._servers_hint, self._forecast_hdr):
            lbl.configure(text_color=p.text_primary)

        for table in (
            self.risk_table,
            self.servers_table,
            self.alerts_table,
            self.anomaly_table,
            self.forecast_table,
            self.demo_servers_table,
            self.rules_table,
        ):
            table.apply_palette(p)

    # --- Data loading & Refresh ---
    def load_data(self, csv_path: Path | None, rules_path: Path | None, *, notify_error: bool) -> bool:
        if csv_path is None or rules_path is None:
            self.bundle = None
            self.source_status_label.configure(
                text="No files loaded — open 'CSV & Rules Import' to select input files."
            )
            self._refresh_all_views()
            return False

        try:
            snapshots = load_snapshots(csv_path)
            rules = load_rules(rules_path)
            bundle = build_analytics_bundle(snapshots, rules, z_threshold=self.z_threshold)
        except MonitorError as exc:
            self.source_status_label.configure(text=f"Load error: {exc}")
            if notify_error:
                messagebox.showerror("Validation Error", str(exc))
            return False

        self.csv_path = csv_path
        self.rules_path = rules_path
        self.snapshots_by_host = snapshots
        self.rules = rules
        self.bundle = bundle
        self.source_status_label.configure(
            text=f"CSV: {csv_path}  |  Rules: {rules_path}  |  "
            f"Servers: {bundle.fleet.total_servers}  |  Alerts: {bundle.fleet.total_alerts}  |  Anomalies: {len(bundle.anomalies)}"
        )
        self._refresh_all_views()
        return True

    def _refresh_all_views(self) -> None:
        self._refresh_dashboard()
        self._refresh_servers_table()
        self._refresh_filter_options()
        self._refresh_analytics_chart()
        self._refresh_anomalies_and_forecasts()
        self._refresh_alerts_table()
        self._refresh_rules_table()
        self._refresh_demo_view()

    def _refresh_dashboard(self) -> None:
        p = self.palette
        if self.bundle is None:
            for card in self.kpi_cards.values():
                card.set_data("0", "No dataset")
            self.risk_table.clear()
            render_chart(self.dash_fig, "Host-wise Storage Comparison", {}, None, p)
            self.dash_canvas.draw_idle()
            return

        f = self.bundle.fleet
        self.kpi_cards["total_servers"].set_data(str(f.total_servers), "Monitored hosts")
        self.kpi_cards["healthy"].set_data(str(f.healthy_servers), "Below warning limits", p.healthy)
        self.kpi_cards["warning"].set_data(str(f.warning_servers), "Approaching limits", p.warning)
        self.kpi_cards["critical"].set_data(str(f.critical_servers), "Immediate attention", p.critical)
        self.kpi_cards["avg_util"].set_data(f"{f.average_utilization_pct:.1f}%", "Fleet mean usage")
        self.kpi_cards["total_cap"].set_data(f"{f.total_capacity_gb:.1f} GB", f"Used: {f.total_used_gb:.1f} GB")
        self.kpi_cards["avail_cap"].set_data(f"{f.total_available_gb:.1f} GB", "Free capacity")
        self.kpi_cards["active_alerts"].set_data(str(f.active_alerts), f"{f.total_alerts} historical")

        self.risk_table.clear()
        for h in self.bundle.hosts_at_risk:
            self.risk_table.insert_row(
                h.host,
                (
                    h.host,
                    h.health.value,
                    f"{h.utilization_pct:.1f}%",
                    _fmt_days(h.estimated_days_to_full),
                    h.active_alerts_count,
                ),
                tags=(h.health.value,),
            )

        render_chart(
            self.dash_fig,
            "Host-wise Storage Comparison",
            self.snapshots_by_host,
            self.bundle,
            p,
        )
        self.dash_canvas.draw_idle()

    def _refresh_servers_table(self) -> None:
        self.servers_table.clear()
        if self.bundle is None:
            return
        for h in self.bundle.hosts:
            self.servers_table.insert_row(
                h.host,
                (
                    h.host,
                    f"{h.used_gb:.1f} GB",
                    f"{h.total_gb:.1f} GB",
                    f"{h.utilization_pct:.1f}%",
                    f"{h.inode_pct:.1f}%",
                    _fmt_growth(h.latest_daily_growth_gb),
                    _fmt_days(h.estimated_days_to_full),
                    h.health.value,
                ),
                tags=(h.health.value,),
            )

    def _refresh_filter_options(self) -> None:
        hosts = ["All Hosts", *sorted(self.snapshots_by_host.keys())]
        self.chart_host_menu.configure(values=hosts)
        if self.chart_host_var.get() not in hosts:
            self.chart_host_var.set("All Hosts")
        self.alert_host_menu.configure(values=hosts)
        if self.alert_host_var.get() not in hosts:
            self.alert_host_var.set("All Hosts")
        whatif_opts = ["Custom Example (800/1000 GB)", *sorted(self.snapshots_by_host.keys())]
        self.whatif_host_menu.configure(values=whatif_opts)

    def _parse_optional_date(self, text: str) -> date | None:
        cleaned = text.strip()
        if not cleaned:
            return None
        try:
            return datetime.strptime(cleaned, "%Y-%m-%d").date()
        except ValueError:
            messagebox.showwarning("Invalid Date", f"Invalid date {cleaned!r}; expected YYYY-MM-DD.")
            return None

    def _refresh_analytics_chart(self) -> None:
        start_d = self._parse_optional_date(self.chart_start_entry.get())
        end_d = self._parse_optional_date(self.chart_end_entry.get())
        render_chart(
            self.analytics_fig,
            self.chart_type_var.get(),
            self.snapshots_by_host,
            self.bundle,
            self.palette,
            selected_host=self.chart_host_var.get(),
            start_date=start_d,
            end_date=end_d,
        )
        self.analytics_canvas.draw_idle()

    def _reset_chart_filters(self) -> None:
        self.chart_host_var.set("All Hosts")
        self.chart_start_entry.delete(0, "end")
        self.chart_end_entry.delete(0, "end")
        self._refresh_analytics_chart()

    def _refresh_alerts_table(self) -> None:
        self.alerts_table.clear()
        self._alerts_by_iid = {}
        if self.bundle is None:
            return

        query = self.alert_search_entry.get().strip().lower()
        host_f = self.alert_host_var.get()
        sev_f = self.alert_sev_var.get()
        type_f = self.alert_type_var.get()

        for idx, a in enumerate(self.bundle.alerts):
            if host_f != "All Hosts" and a.host != host_f:
                continue
            if sev_f != "All Severities" and a.severity.value != sev_f:
                continue
            if type_f != "All Rule Types" and a.rule_type.value != type_f:
                continue
            if query and not (
                query in a.rule_id.lower()
                or query in a.host.lower()
                or query in a.message.lower()
            ):
                continue

            iid = f"alert_{idx}"
            self._alerts_by_iid[iid] = a
            self.alerts_table.insert_row(
                iid,
                (
                    a.rule_id,
                    a.host,
                    a.date.isoformat(),
                    a.rule_type.value,
                    a.severity.value.upper(),
                    a.message,
                ),
                tags=(a.severity.value,),
            )

    def _on_alert_row_selected(self, iid: str) -> None:
        alert = self._alerts_by_iid.get(iid)
        if alert is None:
            return
        rule = next((r for r in self.rules if r.id == alert.rule_id), None)
        exp = explain_alert(alert, rule)
        self.alert_explain_box.configure(state="normal")
        self.alert_explain_box.delete("1.0", "end")
        self.alert_explain_box.insert("1.0", format_alert_explanation_text(exp))
        self.alert_explain_box.configure(state="disabled")

    def _apply_z_threshold(self) -> None:
        raw = self.z_threshold_entry.get().strip()
        try:
            val = float(raw)
            if val <= 0.0 or not math.isfinite(val):
                raise ValueError
        except ValueError:
            messagebox.showwarning("Invalid Z-Threshold", "Z-score threshold must be a positive number (e.g. 2.0).")
            return
        self.z_threshold = val
        if self.snapshots_by_host:
            self.bundle = build_analytics_bundle(self.snapshots_by_host, self.rules, z_threshold=self.z_threshold)
            self._refresh_all_views()

    def _refresh_anomalies_and_forecasts(self) -> None:
        self.anomaly_table.clear()
        self.forecast_table.clear()
        if self.bundle is None:
            return

        row_idx = 0
        for st in self.bundle.anomaly_statuses:
            if st.anomalies:
                for an in st.anomalies:
                    self.anomaly_table.insert_row(
                        f"anom_{row_idx}",
                        (
                            an.date.isoformat(),
                            an.host,
                            f"{an.actual_growth_gb:+.2f} GB/d",
                            f"{an.historical_mean_gb:+.2f} GB/d",
                            f"{an.historical_std_gb:.2f}",
                            f"{an.z_score:.2f}",
                            an.reason,
                        ),
                        tags=("critical",),
                    )
                    row_idx += 1
            else:
                self.anomaly_table.insert_row(
                    f"anom_{row_idx}",
                    (st.status, st.host, "-", "-", "-", "-", st.note),
                    tags=("info",),
                )
                row_idx += 1

        for idx, fc in enumerate(self.bundle.forecasts):
            h_map = {hp.horizon_days: hp for hp in fc.horizons}
            est_date = fc.estimated_full_date.isoformat() if fc.estimated_full_date else "N/A"
            tag = "critical" if (fc.estimated_days_to_full is not None and fc.estimated_days_to_full <= 7.0) else (
                "warning" if (fc.estimated_days_to_full is not None and fc.estimated_days_to_full <= 14.0) else "Healthy"
            )
            self.forecast_table.insert_row(
                f"fc_{idx}",
                (
                    fc.host,
                    f"{fc.used_capacity_gb:.1f}/{fc.total_capacity_gb:.1f} GB",
                    f"{fc.current_utilization_pct:.1f}%",
                    _fmt_growth(fc.average_daily_growth_gb),
                    _fmt_days(fc.estimated_days_to_full),
                    est_date,
                    f"{h_map[7].projected_utilization_pct:.1f}%",
                    f"{h_map[15].projected_utilization_pct:.1f}%",
                    f"{h_map[30].projected_utilization_pct:.1f}%",
                    fc.status_label,
                ),
                tags=(tag,),
            )

    def _prefill_whatif_from_host(self, selection: str) -> None:
        if selection == "Custom Example (800/1000 GB)" or self.bundle is None:
            defaults = ("800", "1000", "10", "800", "1000", "20", "0")
        else:
            summary = next((h for h in self.bundle.hosts if h.host == selection), None)
            if summary is None:
                return
            growth = summary.average_daily_growth_gb if (summary.average_daily_growth_gb and summary.average_daily_growth_gb > 0) else 10.0
            defaults = (
                f"{summary.used_gb:.1f}",
                f"{summary.total_gb:.1f}",
                f"{growth:.2f}",
                f"{summary.used_gb:.1f}",
                f"{summary.total_gb:.1f}",
                f"{growth * 2:.2f}",
                "0",
            )
        for entry, val in zip(
            (
                self.whatif_orig_used,
                self.whatif_orig_total,
                self.whatif_orig_growth,
                self.whatif_sim_used,
                self.whatif_sim_total,
                self.whatif_sim_growth,
                self.whatif_extra_growth,
            ),
            defaults,
        ):
            entry.delete(0, "end")
            entry.insert(0, val)
        self._refresh_whatif()

    def _refresh_whatif(self) -> None:
        self.whatif_result_box.configure(state="normal")
        self.whatif_result_box.delete("1.0", "end")
        try:
            res = run_what_if_simulation(
                float(self.whatif_orig_used.get().strip()),
                float(self.whatif_orig_total.get().strip()),
                float(self.whatif_orig_growth.get().strip()),
                simulated_used_gb=float(self.whatif_sim_used.get().strip()),
                simulated_total_gb=float(self.whatif_sim_total.get().strip()),
                simulated_daily_growth_gb=float(self.whatif_sim_growth.get().strip()),
                growth_increase_gb=float(self.whatif_extra_growth.get().strip() or "0"),
            )
        except (ValueError, MonitorError) as exc:
            self.whatif_result_box.insert("1.0", f"Invalid simulation input: {exc}")
            self.whatif_result_box.configure(state="disabled")
            return

        delta_str = f"{res.delta_days:+.1f} days" if res.delta_days is not None else "N/A"
        lines = [
            res.note,
            "",
            "ORIGINAL SCENARIO",
            f"  Used: {res.original_used_gb:.1f} / {res.original_total_gb:.1f} GB ({res.original_utilization_pct:.1f}%)",
            f"  Remaining Capacity: {res.original_remaining_gb:.1f} GB",
            f"  Daily Growth Rate:  {res.original_daily_growth_gb:+.2f} GB/day",
            f"  Original estimated days until full: {_fmt_days(res.original_days_to_full)}",
            "",
            "SIMULATED WHAT-IF SCENARIO",
            f"  Used: {res.simulated_used_gb:.1f} / {res.simulated_total_gb:.1f} GB ({res.simulated_utilization_pct:.1f}%)",
            f"  Remaining Capacity: {res.simulated_remaining_gb:.1f} GB",
            f"  Daily Growth Rate:  {res.simulated_daily_growth_gb:+.2f} GB/day",
            f"  Simulated estimated days until full: {_fmt_days(res.simulated_days_to_full)}",
            f"  Runway Impact: {delta_str}",
        ]
        self.whatif_result_box.insert("1.0", "\n".join(lines))
        self.whatif_result_box.configure(state="disabled")

    def _on_demo_scenario_selected(self, selected: str) -> None:
        self.demo_simulator.set_scenario(DemoScenario(selected))
        self._refresh_demo_view()

    def _start_demo(self) -> None:
        self._pause_demo()
        self._demo_running = True
        self._schedule_demo_tick()
        self._refresh_demo_view()

    def _schedule_demo_tick(self) -> None:
        if not self._demo_running:
            return
        sec = float(self.demo_interval_var.get().rstrip("s"))
        self._demo_after_id = self.after(int(sec * 1000), self._on_demo_tick)

    def _on_demo_tick(self) -> None:
        if not self._demo_running:
            return
        self.demo_simulator.step()
        self._refresh_demo_view()
        self._schedule_demo_tick()

    def _pause_demo(self) -> None:
        self._demo_running = False
        if self._demo_after_id is not None:
            self.after_cancel(self._demo_after_id)
            self._demo_after_id = None
        self._refresh_demo_view()

    def _step_demo_once(self) -> None:
        self.demo_simulator.step()
        self._refresh_demo_view()

    def _reset_demo(self) -> None:
        self._pause_demo()
        self.demo_simulator.reset(DemoScenario(self.demo_scenario_var.get()))
        self._refresh_demo_view()

    def _refresh_demo_view(self) -> None:
        sim_bundle = self.demo_simulator.evaluate(z_threshold=self.z_threshold)
        f = sim_bundle.fleet
        state = "RUNNING" if self._demo_running else "PAUSED"
        self.demo_summary_lbl.configure(
            text=(
                f"[SIMULATED] Day {self.demo_simulator.current_date.isoformat()} (Step {self.demo_simulator.step_count}) | "
                f"{state} | Avg {f.average_utilization_pct:.1f}% | Alerts {f.active_alerts} | Anomalies {len(sim_bundle.anomalies)}"
            )
        )
        self.demo_servers_table.clear()
        for h in sim_bundle.hosts:
            self.demo_servers_table.insert_row(
                f"sim_{h.host}",
                (
                    h.host,
                    f"{h.used_gb:.1f}/{h.total_gb:.1f} GB",
                    f"{h.utilization_pct:.1f}%",
                    f"{h.inode_pct:.1f}%",
                    _fmt_growth(h.latest_daily_growth_gb),
                    _fmt_days(h.estimated_days_to_full),
                    h.health.value,
                ),
                tags=(h.health.value,),
            )

        feed_lines = [
            f"[SIMULATED] Scenario: {self.demo_simulator.scenario.value} | Latest Alerts ({len(sim_bundle.alerts)}):"
        ]
        for a in sim_bundle.alerts[-5:]:
            feed_lines.append(f"  {a.date.isoformat()} [{a.severity.value.upper()}] {a.host} ({a.rule_id}): {a.message}")
        feed_lines.append(f"\n[SIMULATED] Statistical Z-Score Anomalies ({len(sim_bundle.anomalies)}):")
        if not sim_bundle.anomalies:
            feed_lines.append("  None flagged at current step.")
        else:
            for an in sim_bundle.anomalies[-4:]:
                feed_lines.append(f"  {an.date.isoformat()} {an.host}: Z={an.z_score:.2f} | {an.reason}")
        feed_lines.append("\n[SIMULATED] Capacity Forecasts (Linear Estimate):")
        for fc in sim_bundle.forecasts:
            feed_lines.append(
                f"  {fc.host}: {_fmt_growth(fc.average_daily_growth_gb)} | Est Full: {_fmt_days(fc.estimated_days_to_full)}"
            )
        self.demo_feed_box.configure(state="normal")
        self.demo_feed_box.delete("1.0", "end")
        self.demo_feed_box.insert("1.0", "\n".join(feed_lines))
        self.demo_feed_box.configure(state="disabled")

    def destroy(self) -> None:
        self._demo_running = False
        if self._demo_after_id is not None:
            try:
                self.after_cancel(self._demo_after_id)
            except Exception:
                pass
            self._demo_after_id = None
        super().destroy()

    def _clear_alert_filters(self) -> None:
        self.alert_search_entry.delete(0, "end")
        self.alert_host_var.set("All Hosts")
        self.alert_sev_var.set("All Severities")
        self.alert_type_var.set("All Rule Types")
        self._refresh_alerts_table()

    def _open_server_detail_by_host(self, host: str) -> None:
        if self.bundle is None:
            return
        summary = next((h for h in self.bundle.hosts if h.host == host), None)
        snaps = self.snapshots_by_host.get(host, [])
        if summary is not None:
            ServerDetailDialog(self, summary, snaps, self.bundle, self.palette)

    # --- Import Actions ---
    def _browse_csv(self) -> None:
        selected = filedialog.askopenfilename(
            title="Select Disk Usage CSV",
            filetypes=[("CSV files", "*.csv"), ("All files", "*.*")],
        )
        if selected:
            self.import_csv_entry.delete(0, "end")
            self.import_csv_entry.insert(0, selected)

    def _browse_rules(self) -> None:
        selected = filedialog.askopenfilename(
            title="Select Rules JSON",
            filetypes=[("JSON files", "*.json"), ("All files", "*.*")],
        )
        if selected:
            self.import_rules_entry.delete(0, "end")
            self.import_rules_entry.insert(0, selected)

    def _preview_import_files(self) -> None:
        csv_p = Path(self.import_csv_entry.get().strip())
        rules_p = Path(self.import_rules_entry.get().strip())
        self.import_preview_box.configure(state="normal")
        self.import_preview_box.delete("1.0", "end")

        try:
            snaps = load_snapshots(csv_p)
            rules = load_rules(rules_p)
        except MonitorError as exc:
            self.import_status_label.configure(text=f"Validation failed: {exc}", text_color=self.palette.critical)
            self.import_preview_box.insert("1.0", f"ERROR:\n{exc}\n")
            self.import_preview_box.configure(state="disabled")
            return

        df = pd.read_csv(csv_p)
        preview_lines = [
            f"CSV Validated: {len(df)} row(s), {len(snaps)} host(s)",
            df.head(15).to_string(index=False),
            "",
            f"Rules Validated: {len(rules)} rule(s)",
        ]
        for r in rules:
            preview_lines.append(
                f"  - {r.id}: {r.type.value} threshold={r.threshold} mode={r.mode.value} "
                f"streak={r.streak_days} severity={r.severity.value} enabled={r.enabled}"
            )
        self.import_preview_box.insert("1.0", "\n".join(preview_lines))
        self.import_preview_box.configure(state="disabled")
        self.import_status_label.configure(
            text="Files valid. Click 'Apply to Monitor' to evaluate.",
            text_color=self.palette.healthy,
        )

    def _apply_import_files(self) -> None:
        csv_p = Path(self.import_csv_entry.get().strip())
        rules_p = Path(self.import_rules_entry.get().strip())
        if self.load_data(csv_p, rules_p, notify_error=True):
            self.import_status_label.configure(
                text="Applied and evaluated successfully.",
                text_color=self.palette.healthy,
            )

    # --- Rule Editor Actions ---
    def _refresh_rules_table(self) -> None:
        self.rules_table.clear()
        for r in self.rules:
            self.rules_table.insert_row(
                r.id,
                (
                    r.id,
                    r.type.value,
                    f"{r.threshold}",
                    r.mode.value,
                    f"{r.recovery_threshold}" if r.recovery_threshold is not None else "-",
                    str(r.streak_days),
                    r.severity.value.upper(),
                    "Yes" if r.enabled else "No",
                ),
                tags=(r.severity.value,),
            )

    def _populate_rule_editor(self, rule_id: str) -> None:
        rule = next((r for r in self.rules if r.id == rule_id), None)
        if rule is None:
            return
        self.rule_id_entry.delete(0, "end")
        self.rule_id_entry.insert(0, rule.id)
        self.rule_type_var.set(rule.type.value)
        self.rule_thresh_entry.delete(0, "end")
        self.rule_thresh_entry.insert(0, str(rule.threshold))
        self.rule_mode_var.set(rule.mode.value)
        self._sync_recovery_state()
        self.rule_recovery_entry.delete(0, "end")
        if rule.recovery_threshold is not None:
            self.rule_recovery_entry.insert(0, str(rule.recovery_threshold))
        self.rule_streak_entry.delete(0, "end")
        self.rule_streak_entry.insert(0, str(rule.streak_days))
        self.rule_sev_var.set(rule.severity.value)
        self.rule_enabled_var.set(rule.enabled)
        self.rule_desc_entry.delete(0, "end")
        self.rule_desc_entry.insert(0, rule.description)

    def _sync_recovery_state(self) -> None:
        is_hyst = self.rule_mode_var.get() == TriggerMode.HYSTERESIS.value
        self.rule_recovery_entry.configure(state="normal" if is_hyst else "disabled")
        if not is_hyst:
            self.rule_recovery_entry.delete(0, "end")

    def _build_rule_from_editor(self) -> dict[str, Any]:
        raw: dict[str, Any] = {
            "id": self.rule_id_entry.get().strip(),
            "type": self.rule_type_var.get(),
            "threshold": self.rule_thresh_entry.get().strip(),
            "mode": self.rule_mode_var.get(),
            "enabled": self.rule_enabled_var.get(),
            "severity": self.rule_sev_var.get(),
        }
        desc = self.rule_desc_entry.get().strip()
        if desc:
            raw["description"] = desc
        streak_raw = self.rule_streak_entry.get().strip() or "1"
        try:
            raw["streak_days"] = int(streak_raw)
        except ValueError:
            raw["streak_days"] = streak_raw
        if raw["mode"] == TriggerMode.HYSTERESIS.value:
            rec_raw = self.rule_recovery_entry.get().strip()
            raw["recovery_threshold"] = rec_raw if rec_raw else None
        return raw

    def _save_rule_in_memory(self) -> None:
        candidate_raw = self._build_rule_from_editor()
        existing_dicts = [rule_to_dict(r) for r in self.rules if r.id != candidate_raw["id"]]
        existing_dicts.append(candidate_raw)
        try:
            validated = validate_rule_payload(existing_dicts)
        except MonitorError as exc:
            self.rule_feedback_label.configure(text=f"Invalid rule: {exc}", text_color=self.palette.critical)
            return

        self.rules = validated
        if self.snapshots_by_host:
            self.bundle = build_analytics_bundle(self.snapshots_by_host, self.rules)
        self._refresh_all_views()
        self.rule_feedback_label.configure(
            text=f"Updated rule '{candidate_raw['id']}' in memory. Click 'Save JSON' to persist.",
            text_color=self.palette.healthy,
        )

    def _delete_selected_rule(self) -> None:
        target_id = self.rule_id_entry.get().strip()
        if not target_id:
            return
        new_rules = [r for r in self.rules if r.id != target_id]
        if len(new_rules) == len(self.rules):
            self.rule_feedback_label.configure(text=f"Rule '{target_id}' not found.", text_color=self.palette.warning)
            return
        self.rules = new_rules
        if self.snapshots_by_host:
            self.bundle = build_analytics_bundle(self.snapshots_by_host, self.rules)
        self._refresh_all_views()
        self.rule_feedback_label.configure(
            text=f"Deleted rule '{target_id}' in memory. Click 'Save JSON' to persist.",
            text_color=self.palette.healthy,
        )

    def _persist_rules_json(self) -> None:
        target = self.rules_path
        if target is None:
            chosen = filedialog.asksaveasfilename(
                title="Save Rules JSON",
                defaultextension=".json",
                filetypes=[("JSON files", "*.json")],
            )
            if not chosen:
                return
            target = Path(chosen)
        try:
            save_rules(target, self.rules)
        except MonitorError as exc:
            self.rule_feedback_label.configure(text=f"Save failed: {exc}", text_color=self.palette.critical)
            return
        self.rules_path = target
        self.load_data(self.csv_path, self.rules_path, notify_error=True)
        self.rule_feedback_label.configure(
            text=f"Saved {len(self.rules)} rule(s) safely to {target}.",
            text_color=self.palette.healthy,
        )

    # --- Reports ---
    def _export_report_dialog(self) -> None:
        if self.bundle is None:
            messagebox.showwarning("No Data", "Load CSV snapshots and JSON rules before exporting.")
            return
        kind = self.report_kind_var.get()
        fmt = self.report_fmt_var.get()
        dest = filedialog.asksaveasfilename(
            title=f"Export {kind.title()} Report",
            initialfile=f"disk_monitor_{kind}.{fmt}",
            defaultextension=f".{fmt}",
            filetypes=[(f"{fmt.upper()} files", f"*.{fmt}"), ("All files", "*.*")],
        )
        if not dest:
            return
        try:
            out = export_report(Path(dest), kind, fmt, self.bundle, self.snapshots_by_host)
        except MonitorError as exc:
            self.report_status_label.configure(text=f"Export failed: {exc}", text_color=self.palette.critical)
            messagebox.showerror("Export Failed", str(exc))
            return
        self.report_status_label.configure(
            text=f"Exported {kind} ({fmt.upper()}) to {out}",
            text_color=self.palette.healthy,
        )


def run_gui(argv: list[str] | None = None) -> int:
    """Parse optional GUI launcher arguments and launch CustomTkinter app."""
    parser = argparse.ArgumentParser(
        prog="run_gui.py",
        description="Launch the Server Disk Capacity Monitor Desktop GUI.",
    )
    parser.add_argument("--csv", type=Path, default=None, help="Optional initial CSV snapshot file.")
    parser.add_argument("--rules", type=Path, default=None, help="Optional initial JSON rules file.")
    args = parser.parse_args(argv)

    app = DiskMonitorGUI(csv_path=args.csv, rules_path=args.rules)
    app.mainloop()
    return 0

