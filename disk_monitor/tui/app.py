"""Textual TUI application for Server Disk Capacity Monitor."""

from __future__ import annotations

import argparse
import math
from dataclasses import replace
from pathlib import Path

from rich.text import Text
from textual import on
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Container, Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.timer import Timer
from textual.widgets import (
    Button,
    ContentSwitcher,
    DataTable,
    Footer,
    Header,
    Input,
    Label,
    Select,
    Static,
)

from disk_monitor.analytics import (
    AnalyticsBundle,
    DEFAULT_ANOMALY_Z_THRESHOLD,
    build_analytics_bundle,
    compute_host_series,
)
from disk_monitor.csv_loader import load_snapshots
from disk_monitor.explanations import explain_alert, format_alert_explanation_text
from disk_monitor.models import (
    Alert,
    HealthStatus,
    HostSummary,
    MonitorError,
    Rule,
    RuleType,
    Severity,
    Snapshot,
)
from disk_monitor.report_generator import export_report
from disk_monitor.rules_loader import load_rules, save_rules
from disk_monitor.simulation import DemoScenario, LiveDemoSimulator, run_what_if_simulation

DEFAULT_EXAMPLE_CSV = Path("examples/disk_usage.csv")
DEFAULT_EXAMPLE_RULES = Path("examples/rules.json")

# Industrial Graphite Palette Tokens
COLOR_PRIMARY_TEXT = "#E8E8DF"
COLOR_SECONDARY_TEXT = "#A5AAA1"
COLOR_ACCENT = "#B8A77A"
COLOR_HEALTHY = "#83A58A"
COLOR_WARNING = "#C5A36A"
COLOR_CRITICAL = "#C77D70"
COLOR_TRACK = "#414640"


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


def _health_color(health: HealthStatus) -> str:
    if health is HealthStatus.CRITICAL:
        return COLOR_CRITICAL
    if health is HealthStatus.WARNING:
        return COLOR_WARNING
    return COLOR_HEALTHY


def _severity_color(severity: Severity) -> str:
    if severity is Severity.CRITICAL:
        return COLOR_CRITICAL
    if severity is Severity.WARNING:
        return COLOR_WARNING
    return COLOR_SECONDARY_TEXT


def _progress_bar(pct: float, width: int = 24) -> Text:
    """Render an understated terminal capacity bar using muted semantic colors."""
    clamped = max(0.0, min(100.0, pct))
    filled = round((clamped / 100.0) * width)
    empty = width - filled
    color = COLOR_CRITICAL if pct >= 90.0 else (COLOR_WARNING if pct >= 75.0 else COLOR_HEALTHY)
    bar = Text()
    bar.append("[", style=COLOR_SECONDARY_TEXT)
    bar.append("━" * filled, style=color)
    bar.append("─" * empty, style=COLOR_TRACK)
    bar.append("]", style=COLOR_SECONDARY_TEXT)
    bar.append(f" {pct:5.1f}%", style=color)
    return bar


def _kpi_markup(label: str, value: str, value_color: str = COLOR_PRIMARY_TEXT, sub: str = "") -> str:
    sub_part = f" [{COLOR_SECONDARY_TEXT}]{sub}[/]" if sub else ""
    return f"[{COLOR_SECONDARY_TEXT}]{label.upper()}[/]\n[bold {value_color}]{value}[/]{sub_part}"


class AlertExplanationScreen(ModalScreen[None]):
    """Modal screen showing the 7-point structured explanation for a selected alert."""

    BINDINGS = [
        Binding("escape", "dismiss_modal", "Back"),
        Binding("backspace", "dismiss_modal", "Back"),
    ]

    def __init__(self, alert: Alert, rule: Rule | None = None) -> None:
        super().__init__()
        self.alert = alert
        self.rule = rule

    def compose(self) -> ComposeResult:
        exp = explain_alert(self.alert, self.rule)
        with Container(id="details-modal"):
            with Vertical(id="explain-card"):
                yield Label(
                    f"ALERT EXPLANATION  //  [{_severity_color(exp.severity)}]{exp.severity.value.upper()}[/]  {exp.title}",
                    classes="section-header",
                )
                yield Static(format_alert_explanation_text(exp), id="explain-body")
                yield Button("Close [Esc]", id="close-explain-btn", variant="primary")

    @on(Button.Pressed, "#close-explain-btn")
    def action_dismiss_modal(self) -> None:
        self.dismiss(None)


class ServerDetailsScreen(ModalScreen[None]):
    """Modal screen showing historical measurements, forecasts, and host alerts."""

    BINDINGS = [
        Binding("escape", "dismiss_modal", "Back"),
        Binding("backspace", "dismiss_modal", "Back"),
    ]

    def __init__(
        self,
        summary: HostSummary,
        snapshots: list[Snapshot],
        bundle: AnalyticsBundle,
    ) -> None:
        super().__init__()
        self.summary = summary
        self.snapshots = snapshots
        self.bundle = bundle

    def compose(self) -> ComposeResult:
        s = self.summary
        pred = s.predicted_full_date.isoformat() if s.predicted_full_date else "N/A"
        h_color = _health_color(s.health)
        with Container(id="details-modal"):
            with Vertical(id="details-card"):
                yield Label(
                    f"SERVER DETAILS  //  {s.host}  [{h_color}]{s.health.value.upper()}[/]",
                    classes="section-header",
                )
                yield Static(
                    f"[{COLOR_SECONDARY_TEXT}]ACTUAL ({s.latest_date.isoformat()}):[/] "
                    f"{s.used_gb:.1f} / {s.total_gb:.1f} GB ({s.utilization_pct:.1f}%)  |  "
                    f"Free: {s.free_gb:.1f} GB  |  Inodes: {s.inode_pct:.1f}%\n"
                    f"[{COLOR_SECONDARY_TEXT}]FORECAST (linear avg):[/] "
                    f"Growth {_fmt_growth(s.average_daily_growth_gb)}  |  "
                    f"Est. Days Left: {_fmt_days(s.estimated_days_to_full)}  |  "
                    f"Predicted Full: {pred}  |  Active Alerts: {s.active_alerts_count}",
                    id="details-summary",
                )
                yield Label("HISTORICAL MEASUREMENTS & DAILY ESTIMATES", classes="section-header")
                yield DataTable(id="details-history-table")
                yield Label("HOST ALERTS", classes="section-header")
                yield DataTable(id="details-alerts-table")
                yield Button("Close [Esc]", id="close-details-btn", variant="primary")

    def on_mount(self) -> None:
        hist_table = self.query_one("#details-history-table", DataTable)
        hist_table.cursor_type = "row"
        hist_table.add_columns(
            "Date",
            "Used GB (Actual)",
            "Total GB",
            "Util %",
            "Inode %",
            "Daily Growth",
            "Est. Days Left",
        )
        for pt in compute_host_series(self.snapshots):
            hist_table.add_row(
                pt.date.isoformat(),
                f"{pt.used_gb:.1f}",
                f"{pt.total_gb:.1f}",
                f"{pt.utilization_pct:.1f}%",
                f"{pt.inode_pct:.1f}%",
                _fmt_growth(pt.daily_growth_gb),
                _fmt_days(pt.estimated_days_to_full),
            )

        alerts_table = self.query_one("#details-alerts-table", DataTable)
        alerts_table.cursor_type = "row"
        alerts_table.add_columns("Date", "Rule ID", "Rule Type", "Severity", "Description")
        host_alerts = [a for a in self.bundle.alerts if a.host == self.summary.host]
        for a in host_alerts:
            alerts_table.add_row(
                a.date.isoformat(),
                a.rule_id,
                a.rule_type.value,
                Text(a.severity.value.upper(), style=_severity_color(a.severity)),
                a.message,
            )

    @on(Button.Pressed, "#close-details-btn")
    def action_dismiss_modal(self) -> None:
        self.dismiss(None)


class DiskMonitorTUI(App[None]):
    """Interactive Textual terminal console for Server Disk Capacity Monitor."""

    TITLE = "DISK CAPACITY MONITOR"
    SUB_TITLE = "INFRASTRUCTURE TELEMETRY CONSOLE"
    CSS_PATH = "styles.tcss"

    BINDINGS = [
        Binding("1", "switch_view('dashboard')", "Dashboard"),
        Binding("2", "switch_view('servers')", "Servers"),
        Binding("3", "switch_view('alerts')", "Alerts"),
        Binding("4", "switch_view('analytics')", "Analytics"),
        Binding("5", "switch_view('config')", "Config"),
        Binding("6", "switch_view('help')", "Help"),
        Binding("7", "switch_view('whatif')", "What-If"),
        Binding("8", "switch_view('demo')", "Demo"),
        Binding("question_mark", "switch_view('help')", "Help", show=False),
        Binding("r", "reload_data", "Reload"),
        Binding("q", "quit", "Quit"),
    ]

    def __init__(
        self,
        csv_path: Path | None = None,
        rules_path: Path | None = None,
    ) -> None:
        super().__init__()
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
        self.active_view: str = "dashboard"
        self.last_error: str | None = None
        self._filtered_alerts: list[Alert] = []
        self.demo_simulator = LiveDemoSimulator()
        self._demo_timer: Timer | None = None
        self._demo_running: bool = False

    def compose(self) -> ComposeResult:
        yield Header()
        with Horizontal(id="nav-bar"):
            yield Button("[1] Dashboard", id="nav-dashboard", classes="nav-btn -active")
            yield Button("[2] Servers", id="nav-servers", classes="nav-btn")
            yield Button("[3] Alerts", id="nav-alerts", classes="nav-btn")
            yield Button("[4] Analytics", id="nav-analytics", classes="nav-btn")
            yield Button("[5] Config", id="nav-config", classes="nav-btn")
            yield Button("[6] Help", id="nav-help", classes="nav-btn")
            yield Button("[7] What-If", id="nav-whatif", classes="nav-btn")
            yield Button("[8] Demo", id="nav-demo", classes="nav-btn")
        yield Static("Initializing...", id="status-banner")

        with ContentSwitcher(initial="dashboard", id="view-switcher"):
            # 1. Dashboard
            with VerticalScroll(id="dashboard"):
                with Vertical(id="kpi-strip"):
                    with Horizontal(classes="kpi-group-row"):
                        yield Static("", id="kpi-total", classes="kpi-cell")
                        yield Static("", id="kpi-healthy", classes="kpi-cell")
                        yield Static("", id="kpi-warning", classes="kpi-cell")
                        yield Static("", id="kpi-critical", classes="kpi-cell")
                    yield Static("", classes="kpi-group-divider")
                    with Horizontal(classes="kpi-group-row"):
                        yield Static("", id="kpi-avg-util", classes="kpi-cell")
                        yield Static("", id="kpi-used", classes="kpi-cell")
                        yield Static("", id="kpi-avail", classes="kpi-cell")
                        yield Static("", id="kpi-alerts", classes="kpi-cell")

                with Vertical(classes="section-block"):
                    yield Label("CAPACITY UTILIZATION & FORECASTS", classes="section-header")
                    yield Static("No data loaded.", id="dashboard-bars", classes="section-body")

                with Vertical(classes="section-block"):
                    yield Label("SERVERS AT RISK & RECENT ALERTS", classes="section-header")
                    yield Static("No data loaded.", id="dashboard-risks", classes="section-body")

            # 2. Servers
            with Vertical(id="servers"):
                yield Label(
                    "MONITORED SERVERS  //  Select row and press [Enter] for host details",
                    classes="section-title",
                )
                yield DataTable(id="servers-table")

            # 3. Alert Center + Explanations
            with Vertical(id="alerts"):
                with Horizontal(classes="filter-bar"):
                    yield Input(placeholder="Filter host...", id="alert-filter-host", classes="filter-input")
                    yield Input(placeholder="Date (YYYY-MM-DD)...", id="alert-filter-date", classes="filter-input")
                    yield Select(
                        [
                            ("All Severities", "all"),
                            ("Critical", "critical"),
                            ("Warning", "warning"),
                            ("Info", "info"),
                        ],
                        value="all",
                        id="alert-filter-severity",
                        classes="filter-select",
                    )
                    yield Select(
                        [
                            ("All Rule Types", "all"),
                            ("utilization_pct", "utilization_pct"),
                            ("daily_growth_gb", "daily_growth_gb"),
                            ("days_to_full", "days_to_full"),
                            ("inode_divergence", "inode_divergence"),
                        ],
                        value="all",
                        id="alert-filter-type",
                        classes="filter-select",
                    )
                    yield Button("Clear", id="alert-filter-clear")
                yield Label(
                    "ALERT CENTER  //  Select an alert row and press [Enter] for 7-point explanation & action",
                    classes="section-title",
                )
                yield DataTable(id="alerts-table")

            # 4. Analytics (Z-Score Anomaly Detection + 7/15/30-Day Forecasts + Alert Frequencies)
            with VerticalScroll(id="analytics"):
                with Horizontal(classes="filter-bar"):
                    yield Label("Z-Score Threshold:", classes="form-label")
                    yield Input(value="2.0", id="analytics-z-input", classes="small-input")
                    yield Button("Apply Z", id="analytics-z-btn")
                with Vertical(classes="section-block"):
                    yield Label(
                        "STATISTICAL GROWTH ANOMALIES (Z-SCORE ANALYSIS — SEPARATE FROM RULES)",
                        classes="section-header",
                    )
                    yield Static("No data loaded.", id="analytics-anomalies", classes="section-body")
                with Vertical(classes="section-block"):
                    yield Label(
                        "PREDICTIVE CAPACITY FORECASTS (7 / 15 / 30-DAY LINEAR ESTIMATES — NOT GUARANTEES)",
                        classes="section-header",
                    )
                    yield Static("No data loaded.", id="analytics-trends", classes="section-body")
                with Vertical(classes="section-block"):
                    yield Label("ALERT FREQUENCY SUMMARIES", classes="section-header")
                    yield Static("No data loaded.", id="analytics-frequencies", classes="section-body")

            # 5. Configuration & Exports
            with Vertical(id="config"):
                with Vertical(classes="config-panel"):
                    yield Label("DATA SOURCES & REPORT EXPORT", classes="section-header")
                    with Horizontal(classes="form-row"):
                        yield Label("CSV Path:", classes="form-label")
                        yield Input(
                            value=str(self.csv_path) if self.csv_path else "",
                            placeholder="disk_usage.csv",
                            id="config-csv-input",
                            classes="form-field",
                        )
                    with Horizontal(classes="form-row"):
                        yield Label("Rules JSON Path:", classes="form-label")
                        yield Input(
                            value=str(self.rules_path) if self.rules_path else "",
                            placeholder="rules.json",
                            id="config-rules-input",
                            classes="form-field",
                        )
                    with Horizontal(classes="form-row"):
                        yield Button("Load & Evaluate", id="config-load-btn", variant="primary", classes="action-btn")
                        yield Button("Export JSON", id="export-json-btn", classes="action-btn")
                        yield Button("Export CSV", id="export-csv-btn", classes="action-btn")
                        yield Button("Export PDF", id="export-pdf-btn", classes="action-btn")
                    yield Static("", id="config-feedback")
                yield Label(
                    "MONITORING RULES  //  Select row and press [Enter] to toggle Enabled/Disabled",
                    classes="section-title",
                )
                yield DataTable(id="config-rules-table")

            # 6. Help
            with VerticalScroll(id="help"):
                yield Static(
                    f"[bold {COLOR_ACCENT}]SERVER DISK CAPACITY MONITOR  //  OPERATOR GUIDE[/]\n\n"
                    f"[bold {COLOR_PRIMARY_TEXT}]NAVIGATION SHORTCUTS[/]\n"
                    f"  [{COLOR_ACCENT}]1..8[/]    Switch views: Dashboard, Servers, Alerts, Analytics, Config, Help, What-If, Demo\n"
                    f"  [{COLOR_ACCENT}]?[/]       Open Help screen\n"
                    f"  [{COLOR_ACCENT}]r[/]       Reload current CSV and JSON files\n"
                    f"  [{COLOR_ACCENT}]Enter[/]   Open Server Details (Servers), Alert Explanation (Alerts), or Toggle Rule (Config)\n"
                    f"  [{COLOR_ACCENT}]Esc[/]     Close modal details and return\n"
                    f"  [{COLOR_ACCENT}]q[/]       Quit console\n\n"
                    f"[bold {COLOR_PRIMARY_TEXT}]STATISTICAL ANOMALY & FORECASTING FORMULAS[/]\n"
                    f"  • Z-Score Anomaly   : (current_growth - moving_avg) / moving_std > Z_threshold (default 2.0)\n"
                    f"  • Avg Daily Growth  : Total positive storage growth / Observed daily transitions\n"
                    f"  • Est. Days to Full : Remaining capacity / Avg daily growth (only when growth > 0)\n",
                    classes="help-box",
                )

            # 7. What-If Simulation
            with VerticalScroll(id="whatif"):
                yield Static(
                    "SIMULATED WHAT-IF CALCULATOR  //  Operates on temporary values only (CSV & JSON files untouched)",
                    classes="sim-banner",
                )
                with Vertical(classes="config-panel"):
                    with Horizontal(classes="form-row"):
                        yield Label("Original Used GB:", classes="form-label")
                        yield Input(value="800", id="whatif-orig-used", classes="small-input")
                        yield Label("Total GB:", classes="form-label")
                        yield Input(value="1000", id="whatif-orig-total", classes="small-input")
                        yield Label("Orig Growth/d:", classes="form-label")
                        yield Input(value="10", id="whatif-orig-growth", classes="small-input")
                    with Horizontal(classes="form-row"):
                        yield Label("Sim Used GB:", classes="form-label")
                        yield Input(value="800", id="whatif-sim-used", classes="small-input")
                        yield Label("Sim Total GB:", classes="form-label")
                        yield Input(value="1000", id="whatif-sim-total", classes="small-input")
                        yield Label("Sim Growth/d:", classes="form-label")
                        yield Input(value="20", id="whatif-sim-growth", classes="small-input")
                    with Horizontal(classes="form-row"):
                        yield Label("Extra +Growth/d:", classes="form-label")
                        yield Input(value="0", id="whatif-extra-growth", classes="small-input")
                        yield Button("Simulate", id="whatif-run-btn", variant="primary")
                with Vertical(classes="section-block"):
                    yield Label("SIMULATION COMPARISON", classes="section-header")
                    yield Static("", id="whatif-result", classes="section-body")

            # 8. Live Demo Mode
            with VerticalScroll(id="demo"):
                yield Static(
                    "SIMULATED DEMO MODE  //  Generated synthetic fleet data — NOT live server telemetry",
                    classes="sim-banner",
                )
                with Horizontal(classes="filter-bar"):
                    yield Select(
                        [(s.value, s.value) for s in DemoScenario],
                        value=DemoScenario.NORMAL.value,
                        id="demo-scenario-select",
                        classes="filter-select",
                    )
                    yield Select(
                        [("1.0s interval", "1.0"), ("2.0s interval", "2.0"), ("3.0s interval", "3.0")],
                        value="1.5" if False else "2.0",
                        id="demo-interval-select",
                        classes="filter-select",
                    )
                    yield Button("Start", id="demo-start-btn", variant="primary", classes="action-btn")
                    yield Button("Pause", id="demo-pause-btn", classes="action-btn")
                    yield Button("Resume", id="demo-resume-btn", classes="action-btn")
                    yield Button("Step +1d", id="demo-step-btn", classes="action-btn")
                    yield Button("Reset", id="demo-reset-btn", classes="action-btn")
                with Vertical(classes="section-block"):
                    yield Label("SIMULATED FLEET STATUS", classes="section-header")
                    yield Static("", id="demo-status-body", classes="section-body")
                with Vertical(classes="section-block"):
                    yield Label("SIMULATED ALERTS, ANOMALIES & FORECASTS", classes="section-header")
                    yield Static("", id="demo-alerts-body", classes="section-body")

        yield Footer()

    def on_mount(self) -> None:
        servers_table = self.query_one("#servers-table", DataTable)
        servers_table.cursor_type = "row"
        servers_table.add_columns(
            "Hostname",
            "Used GB",
            "Total GB",
            "Util %",
            "Inode %",
            "Daily Growth",
            "Est. Days Full",
            "Health",
        )

        alerts_table = self.query_one("#alerts-table", DataTable)
        alerts_table.cursor_type = "row"
        alerts_table.add_columns("Alert ID", "Hostname", "Date", "Rule Type", "Severity", "Description")

        rules_table = self.query_one("#config-rules-table", DataTable)
        rules_table.cursor_type = "row"
        rules_table.add_columns("ID", "Type", "Threshold", "Mode", "Recovery", "Streak", "Severity", "Enabled")

        self.load_from_paths(self.csv_path, self.rules_path)
        self._refresh_whatif()
        self._refresh_demo_view()

    def load_from_paths(self, csv_path: Path | None, rules_path: Path | None) -> bool:
        """Load CSV and JSON files using the shared backend and refresh all views."""
        if csv_path is None or rules_path is None:
            self.bundle = None
            self.last_error = None
            self._set_status("No files loaded. Open [5] Config to load a CSV and rules JSON file.", is_error=False)
            self._refresh_all_views()
            return False

        try:
            snapshots = load_snapshots(csv_path)
            rules = load_rules(rules_path)
            bundle = build_analytics_bundle(snapshots, rules, z_threshold=self.z_threshold)
        except MonitorError as exc:
            self.last_error = str(exc)
            self._set_status(f"ERROR: {exc}", is_error=True)
            return False

        self.csv_path = csv_path
        self.rules_path = rules_path
        self.snapshots_by_host = snapshots
        self.rules = rules
        self.bundle = bundle
        self.last_error = None
        self._set_status(
            f"SERVERS {bundle.fleet.total_servers}  |  RULES {len(rules)}  |  "
            f"ALERTS {bundle.fleet.total_alerts}  |  ANOMALIES {len(bundle.anomalies)}  |  CSV: {csv_path}",
            is_error=False,
        )
        self._refresh_all_views()
        return True

    def _set_status(self, message: str, *, is_error: bool) -> None:
        banner = self.query_one("#status-banner", Static)
        banner.update(message)
        banner.set_class(is_error, "-error")

    def _refresh_all_views(self) -> None:
        self._refresh_dashboard()
        self._refresh_servers_table()
        self._refresh_alerts_table()
        self._refresh_analytics()
        self._refresh_config_rules()

    def _refresh_dashboard(self) -> None:
        if self.bundle is None:
            for card_id, label, val in [
                ("#kpi-total", "Total Servers", "0"),
                ("#kpi-healthy", "Healthy", "0"),
                ("#kpi-warning", "Warning", "0"),
                ("#kpi-critical", "Critical", "0"),
                ("#kpi-avg-util", "Avg Utilization", "0.0%"),
                ("#kpi-used", "Total Used", "0.0 GB"),
                ("#kpi-avail", "Available", "0.0 GB"),
                ("#kpi-alerts", "Active Alerts", "0"),
            ]:
                self.query_one(card_id, Static).update(_kpi_markup(label, val))
            self.query_one("#dashboard-bars", Static).update("Load a CSV and JSON rule file in [5] Config.")
            self.query_one("#dashboard-risks", Static).update("No servers monitored.")
            return

        f = self.bundle.fleet
        self.query_one("#kpi-total", Static).update(_kpi_markup("Total Servers", str(f.total_servers)))
        self.query_one("#kpi-healthy", Static).update(
            _kpi_markup("Healthy", str(f.healthy_servers), COLOR_HEALTHY)
        )
        self.query_one("#kpi-warning", Static).update(
            _kpi_markup("Warning", str(f.warning_servers), COLOR_WARNING)
        )
        self.query_one("#kpi-critical", Static).update(
            _kpi_markup("Critical", str(f.critical_servers), COLOR_CRITICAL)
        )
        self.query_one("#kpi-avg-util", Static).update(
            _kpi_markup("Avg Utilization", f"{f.average_utilization_pct:.1f}%")
        )
        self.query_one("#kpi-used", Static).update(
            _kpi_markup("Total Used", f"{f.total_used_gb:.1f} GB", sub=f"/ {f.total_capacity_gb:.0f} GB")
        )
        self.query_one("#kpi-avail", Static).update(
            _kpi_markup("Available", f"{f.total_available_gb:.1f} GB")
        )
        alert_color = COLOR_CRITICAL if f.active_alerts > 0 else COLOR_HEALTHY
        self.query_one("#kpi-alerts", Static).update(
            _kpi_markup("Active Alerts", str(f.active_alerts), alert_color, sub=f"({f.total_alerts} hist)")
        )

        bars = Text()
        if not self.bundle.hosts:
            bars.append("No host snapshots in CSV.", style=COLOR_SECONDARY_TEXT)
        else:
            bars.append(
                f"{'HOST':<14} {'CAPACITY':<32}  {'INODE':>6}  {'EST FULL':>8}  {'STATUS'}\n",
                style=f"bold {COLOR_SECONDARY_TEXT}",
            )
            bars.append("─" * 78, style=COLOR_TRACK)
            for h in self.bundle.hosts:
                bars.append("\n")
                bars.append(f"{h.host:<14} ", style=f"bold {COLOR_PRIMARY_TEXT}")
                bars.append_text(_progress_bar(h.utilization_pct, width=22))
                bars.append(f"  {h.inode_pct:5.1f}%  ", style=COLOR_PRIMARY_TEXT)
                bars.append(f"{_fmt_days(h.estimated_days_to_full):>8}  ", style=COLOR_PRIMARY_TEXT)
                bars.append(f"{h.health.value.upper():<8}", style=f"bold {_health_color(h.health)}")
        self.query_one("#dashboard-bars", Static).update(bars)

        risk_lines: list[str] = []
        if not self.bundle.hosts_at_risk:
            risk_lines.append(f"[{COLOR_HEALTHY}]All monitored servers are Healthy.[/]")
        else:
            for h in self.bundle.hosts_at_risk:
                color = _health_color(h.health)
                risk_lines.append(
                    f"[bold {color}]{h.health.value.upper():<8}[/] {h.host:<14} "
                    f"[{COLOR_SECONDARY_TEXT}]Util[/] {h.utilization_pct:5.1f}%  |  "
                    f"[{COLOR_SECONDARY_TEXT}]Inode[/] {h.inode_pct:5.1f}%  |  "
                    f"[{COLOR_SECONDARY_TEXT}]Est Full[/] {_fmt_days(h.estimated_days_to_full):<6}  |  "
                    f"[{COLOR_SECONDARY_TEXT}]Active Alerts[/] {h.active_alerts_count}"
                )
        if self.bundle.alerts:
            risk_lines.append(f"\n[bold {COLOR_SECONDARY_TEXT}]RECENT ALERTS[/]")
            for a in self.bundle.alerts[-5:]:
                sev_c = _severity_color(a.severity)
                risk_lines.append(
                    f"  [{COLOR_SECONDARY_TEXT}]{a.date.isoformat()}[/] "
                    f"[{sev_c}]{a.severity.value.upper():<8}[/] "
                    f"[bold]{a.host:<12}[/] [{COLOR_ACCENT}]{a.rule_id:<16}[/] {a.message}"
                )
        self.query_one("#dashboard-risks", Static).update("\n".join(risk_lines))

    def _refresh_servers_table(self) -> None:
        table = self.query_one("#servers-table", DataTable)
        table.clear()
        if self.bundle is None:
            return
        for h in self.bundle.hosts:
            table.add_row(
                h.host,
                f"{h.used_gb:.1f} GB",
                f"{h.total_gb:.1f} GB",
                f"{h.utilization_pct:.1f}%",
                f"{h.inode_pct:.1f}%",
                _fmt_growth(h.latest_daily_growth_gb),
                _fmt_days(h.estimated_days_to_full),
                Text(h.health.value.upper(), style=_health_color(h.health)),
                key=h.host,
            )

    def _refresh_alerts_table(self) -> None:
        table = self.query_one("#alerts-table", DataTable)
        table.clear()
        self._filtered_alerts = []
        if self.bundle is None:
            return

        host_q = self.query_one("#alert-filter-host", Input).value.strip().lower()
        date_q = self.query_one("#alert-filter-date", Input).value.strip()
        sev_q = str(self.query_one("#alert-filter-severity", Select).value)
        type_q = str(self.query_one("#alert-filter-type", Select).value)

        for idx, a in enumerate(self.bundle.alerts):
            if host_q and host_q not in a.host.lower():
                continue
            if date_q and date_q not in a.date.isoformat():
                continue
            if sev_q != "all" and a.severity.value != sev_q:
                continue
            if type_q != "all" and a.rule_type.value != type_q:
                continue
            row_idx = len(self._filtered_alerts)
            self._filtered_alerts.append(a)
            table.add_row(
                a.rule_id,
                a.host,
                a.date.isoformat(),
                a.rule_type.value,
                Text(a.severity.value.upper(), style=_severity_color(a.severity)),
                a.message,
                key=f"{row_idx}_{idx}",
            )

    def _refresh_analytics(self) -> None:
        if self.bundle is None:
            self.query_one("#analytics-anomalies", Static).update("No data loaded.")
            self.query_one("#analytics-trends", Static).update("No data loaded.")
            self.query_one("#analytics-frequencies", Static).update("No data loaded.")
            return

        anom_lines = [
            f"[{COLOR_SECONDARY_TEXT}]Statistical growth spike detection (Moving Avg + StdDev + Z-Score > {self.bundle.z_threshold:.2f}). Separate from assessment rules.[/]"
        ]
        for st in self.bundle.anomaly_statuses:
            col = COLOR_CRITICAL if st.anomalies else COLOR_SECONDARY_TEXT
            anom_lines.append(f"  [bold]{st.host:<14}[/] [{col}]{st.status:<22}[/] {st.note}")
        if self.bundle.anomalies:
            anom_lines.append(f"\n[bold {COLOR_WARNING}]FLAGGED GROWTH ANOMALIES[/]")
            for an in self.bundle.anomalies:
                anom_lines.append(
                    f"  {an.date.isoformat()}  [bold]{an.host:<12}[/]  "
                    f"Actual {an.actual_growth_gb:+.2f} GB/d | Avg {an.historical_mean_gb:+.2f} GB/d | "
                    f"Z={an.z_score:.2f} | {an.reason}"
                )
        self.query_one("#analytics-anomalies", Static).update("\n".join(anom_lines))

        trend_lines = [
            f"[{COLOR_SECONDARY_TEXT}]"
            f"{'HOST':<14} {'UTIL':>6}  {'POS AVG/D':>10}  {'EST FULL':>8}  {'7D':>6}  {'15D':>6}  {'30D':>6}  {'EST DATE'}[/]"
        ]
        trend_lines.append(f"[{COLOR_TRACK}]{'─' * 86}[/]")
        for fc in self.bundle.forecasts:
            pred = fc.estimated_full_date.isoformat() if fc.estimated_full_date else "N/A"
            h_map = {hp.horizon_days: hp for hp in fc.horizons}
            d7 = f"{h_map[7].projected_utilization_pct:5.1f}%"
            d15 = f"{h_map[15].projected_utilization_pct:5.1f}%"
            d30 = f"{h_map[30].projected_utilization_pct:5.1f}%"
            trend_lines.append(
                f"[bold]{fc.host:<14}[/] {fc.current_utilization_pct:5.1f}%  "
                f"{_fmt_growth(fc.average_daily_growth_gb):>10}  "
                f"{_fmt_days(fc.estimated_days_to_full):>8}  "
                f"{d7:>6}  {d15:>6}  {d30:>6}  {pred}"
            )
        trend_lines.append(f"\n[{COLOR_SECONDARY_TEXT}]Note: Forecasts are linear estimates from positive growth transitions, not guaranteed predictions.[/]")
        self.query_one("#analytics-trends", Static).update("\n".join(trend_lines))

        freq_lines = [f"[bold {COLOR_SECONDARY_TEXT}]BY SEVERITY[/]"]
        for sev in Severity:
            count = self.bundle.alerts_by_severity.get(sev, 0)
            bar = "━" * min(count, 28)
            freq_lines.append(f"  [{_severity_color(sev)}]{sev.value.upper():<10}[/] [{_severity_color(sev)}]{bar}[/] ({count})")

        freq_lines.append(f"\n[bold {COLOR_SECONDARY_TEXT}]BY RULE TYPE[/]")
        for rt in RuleType:
            count = self.bundle.alerts_by_rule_type.get(rt, 0)
            bar = "━" * min(count, 28)
            freq_lines.append(f"  {rt.value:<18} [{COLOR_ACCENT}]{bar}[/] ({count})")

        freq_lines.append(f"\n[bold {COLOR_SECONDARY_TEXT}]BY DATE[/]")
        if not self.bundle.alerts_by_date:
            freq_lines.append(f"  [{COLOR_SECONDARY_TEXT}]No historical alerts.[/]")
        else:
            for dt, count in self.bundle.alerts_by_date.items():
                bar = "━" * min(count, 28)
                freq_lines.append(f"  {dt.isoformat()}  [{COLOR_ACCENT}]{bar}[/] ({count})")

        self.query_one("#analytics-frequencies", Static).update("\n".join(freq_lines))

    def _refresh_config_rules(self) -> None:
        table = self.query_one("#config-rules-table", DataTable)
        table.clear()
        for rule in self.rules:
            rec = f"{rule.recovery_threshold}" if rule.recovery_threshold is not None else "-"
            table.add_row(
                rule.id,
                rule.type.value,
                f"{rule.threshold}",
                rule.mode.value,
                rec,
                str(rule.streak_days),
                Text(rule.severity.value.upper(), style=_severity_color(rule.severity)),
                Text("YES", style=COLOR_HEALTHY) if rule.enabled else Text("NO", style=COLOR_SECONDARY_TEXT),
                key=rule.id,
            )

    def _refresh_whatif(self) -> None:
        out = self.query_one("#whatif-result", Static)
        try:
            orig_used = float(self.query_one("#whatif-orig-used", Input).value.strip())
            orig_total = float(self.query_one("#whatif-orig-total", Input).value.strip())
            orig_growth = float(self.query_one("#whatif-orig-growth", Input).value.strip())
            sim_used = float(self.query_one("#whatif-sim-used", Input).value.strip())
            sim_total = float(self.query_one("#whatif-sim-total", Input).value.strip())
            sim_growth = float(self.query_one("#whatif-sim-growth", Input).value.strip())
            extra_growth = float(self.query_one("#whatif-extra-growth", Input).value.strip() or "0")
            res = run_what_if_simulation(
                orig_used,
                orig_total,
                orig_growth,
                simulated_used_gb=sim_used,
                simulated_total_gb=sim_total,
                simulated_daily_growth_gb=sim_growth,
                growth_increase_gb=extra_growth,
            )
        except (ValueError, MonitorError) as exc:
            out.update(f"[{COLOR_CRITICAL}]Invalid simulation input: {exc}[/]")
            return

        delta_str = (
            f"{res.delta_days:+.1f} days"
            if res.delta_days is not None
            else "N/A (non-finite runway)"
        )
        out.update(
            f"[bold {COLOR_SECONDARY_TEXT}]ORIGINAL[/]\n"
            f"  Used: {res.original_used_gb:.1f} / {res.original_total_gb:.1f} GB "
            f"({res.original_utilization_pct:.1f}%)  |  Remaining: {res.original_remaining_gb:.1f} GB  |  "
            f"Growth: {res.original_daily_growth_gb:+.2f} GB/day\n"
            f"  Original estimated days until full: [bold]{_fmt_days(res.original_days_to_full)}[/]\n\n"
            f"[bold {COLOR_ACCENT}]SIMULATED[/]\n"
            f"  Used: {res.simulated_used_gb:.1f} / {res.simulated_total_gb:.1f} GB "
            f"({res.simulated_utilization_pct:.1f}%)  |  Remaining: {res.simulated_remaining_gb:.1f} GB  |  "
            f"Growth: {res.simulated_daily_growth_gb:+.2f} GB/day\n"
            f"  Simulated estimated days until full: [bold {COLOR_WARNING}]{_fmt_days(res.simulated_days_to_full)}[/]  "
            f"(Impact: {delta_str})\n\n"
            f"[{COLOR_SECONDARY_TEXT}]{res.note}[/]"
        )

    def _refresh_demo_view(self) -> None:
        sim_bundle = self.demo_simulator.evaluate(z_threshold=self.z_threshold)
        f = sim_bundle.fleet
        state_lbl = "RUNNING" if self._demo_running else "PAUSED"
        lines = [
            f"[{COLOR_WARNING}][SIMULATED][/] Scenario: [bold]{self.demo_simulator.scenario.value}[/]  |  "
            f"Day: {self.demo_simulator.current_date.isoformat()} (Step {self.demo_simulator.step_count})  |  "
            f"State: {state_lbl}",
            f"Fleet: {f.total_servers} servers (Healthy {f.healthy_servers}, Warning {f.warning_servers}, "
            f"Critical {f.critical_servers})  |  Avg Util: {f.average_utilization_pct:.1f}%  |  "
            f"Active Alerts: {f.active_alerts}  |  Anomalies: {len(sim_bundle.anomalies)}\n",
        ]
        for h in sim_bundle.hosts:
            hc = _health_color(h.health)
            lines.append(
                f"  [bold]{h.host:<15}[/] {h.used_gb:6.1f}/{h.total_gb:6.1f} GB "
                f"({h.utilization_pct:5.1f}%)  Inode {h.inode_pct:5.1f}%  "
                f"Growth {_fmt_growth(h.latest_daily_growth_gb):>11}  "
                f"Est {_fmt_days(h.estimated_days_to_full):>7}  [{hc}]{h.health.value.upper()}[/]"
            )
        self.query_one("#demo-status-body", Static).update("\n".join(lines))

        detail_lines = [f"[bold {COLOR_SECONDARY_TEXT}]RECENT SIMULATED ALERTS ({len(sim_bundle.alerts)} total)[/]"]
        if not sim_bundle.alerts:
            detail_lines.append("  No simulated alerts triggered yet.")
        else:
            for a in sim_bundle.alerts[-6:]:
                detail_lines.append(
                    f"  {a.date.isoformat()} [{_severity_color(a.severity)}]{a.severity.value.upper():<8}[/] "
                    f"{a.host:<13} ({a.rule_id}): {a.message}"
                )
        detail_lines.append(f"\n[bold {COLOR_SECONDARY_TEXT}]SIMULATED Z-SCORE ANOMALIES ({len(sim_bundle.anomalies)})[/]")
        if not sim_bundle.anomalies:
            detail_lines.append("  No statistical growth anomalies flagged yet.")
        else:
            for an in sim_bundle.anomalies[-4:]:
                detail_lines.append(f"  {an.date.isoformat()} {an.host:<13} Z={an.z_score:.2f} | {an.reason}")
        self.query_one("#demo-alerts-body", Static).update("\n".join(detail_lines))

    def _stop_demo_timer(self) -> None:
        if self._demo_timer is not None:
            self._demo_timer.stop()
            self._demo_timer = None
        self._demo_running = False

    def _start_demo_timer(self) -> None:
        self._stop_demo_timer()
        interval = float(str(self.query_one("#demo-interval-select", Select).value))
        self._demo_running = True
        self._demo_timer = self.set_interval(interval, self._on_demo_tick)
        self._refresh_demo_view()

    def _on_demo_tick(self) -> None:
        self.demo_simulator.step()
        self._refresh_demo_view()

    def action_switch_view(self, view_name: str) -> None:
        self.active_view = view_name
        self.query_one("#view-switcher", ContentSwitcher).current = view_name
        for name in ("dashboard", "servers", "alerts", "analytics", "config", "help", "whatif", "demo"):
            btn = self.query_one(f"#nav-{name}", Button)
            btn.set_class(name == view_name, "-active")

    def action_reload_data(self) -> None:
        self.load_from_paths(self.csv_path, self.rules_path)

    @on(Button.Pressed, ".nav-btn")
    def _handle_nav_button(self, event: Button.Pressed) -> None:
        if event.button.id and event.button.id.startswith("nav-"):
            self.action_switch_view(event.button.id.removeprefix("nav-"))

    @on(DataTable.RowSelected, "#servers-table")
    def _handle_server_selected(self, event: DataTable.RowSelected) -> None:
        if self.bundle is None or event.row_key.value is None:
            return
        host = str(event.row_key.value)
        summary = next((h for h in self.bundle.hosts if h.host == host), None)
        snaps = self.snapshots_by_host.get(host, [])
        if summary is not None:
            self.push_screen(ServerDetailsScreen(summary, snaps, self.bundle))

    @on(DataTable.RowSelected, "#alerts-table")
    def _handle_alert_selected(self, event: DataTable.RowSelected) -> None:
        if event.cursor_row < 0 or event.cursor_row >= len(self._filtered_alerts):
            return
        alert = self._filtered_alerts[event.cursor_row]
        rule = next((r for r in self.rules if r.id == alert.rule_id), None)
        self.push_screen(AlertExplanationScreen(alert, rule))

    @on(DataTable.RowSelected, "#config-rules-table")
    def _handle_rule_toggle(self, event: DataTable.RowSelected) -> None:
        if self.rules_path is None or event.row_key.value is None:
            return
        rule_id = str(event.row_key.value)
        updated: list[Rule] = []
        toggled_rule: Rule | None = None
        for r in self.rules:
            if r.id == rule_id:
                toggled_rule = replace(r, enabled=not r.enabled)
                updated.append(toggled_rule)
            else:
                updated.append(r)
        if toggled_rule is None:
            return
        try:
            save_rules(self.rules_path, updated)
        except MonitorError as exc:
            self.query_one("#config-feedback", Static).update(f"[{COLOR_CRITICAL}]Save failed: {exc}[/]")
            return
        self.load_from_paths(self.csv_path, self.rules_path)
        state = "enabled" if toggled_rule.enabled else "disabled"
        self.query_one("#config-feedback", Static).update(
            f"[{COLOR_HEALTHY}]Saved {self.rules_path}: rule '{rule_id}' {state}.[/]"
        )

    @on(Input.Changed, "#alert-filter-host")
    @on(Input.Changed, "#alert-filter-date")
    @on(Select.Changed, "#alert-filter-severity")
    @on(Select.Changed, "#alert-filter-type")
    def _handle_alert_filter_changed(self) -> None:
        self._refresh_alerts_table()

    @on(Button.Pressed, "#alert-filter-clear")
    def _handle_clear_filters(self) -> None:
        self.query_one("#alert-filter-host", Input).value = ""
        self.query_one("#alert-filter-date", Input).value = ""
        self.query_one("#alert-filter-severity", Select).value = "all"
        self.query_one("#alert-filter-type", Select).value = "all"
        self._refresh_alerts_table()

    @on(Button.Pressed, "#analytics-z-btn")
    def _handle_apply_z(self) -> None:
        raw = self.query_one("#analytics-z-input", Input).value.strip()
        try:
            val = float(raw)
            if val <= 0 or not math.isfinite(val):
                raise ValueError
        except ValueError:
            self._set_status("ERROR: Z-score threshold must be a positive number.", is_error=True)
            return
        self.z_threshold = val
        if self.csv_path and self.rules_path:
            self.load_from_paths(self.csv_path, self.rules_path)
        else:
            self._refresh_analytics()

    @on(Button.Pressed, "#whatif-run-btn")
    def _handle_whatif_run(self) -> None:
        self._refresh_whatif()

    @on(Select.Changed, "#demo-scenario-select")
    def _handle_demo_scenario_change(self, event: Select.Changed) -> None:
        if event.value is not None:
            self.demo_simulator.set_scenario(DemoScenario(str(event.value)))
            self._refresh_demo_view()

    @on(Button.Pressed, "#demo-start-btn")
    @on(Button.Pressed, "#demo-resume-btn")
    def _handle_demo_start(self) -> None:
        self._start_demo_timer()

    @on(Button.Pressed, "#demo-pause-btn")
    def _handle_demo_pause(self) -> None:
        self._stop_demo_timer()
        self._refresh_demo_view()

    @on(Button.Pressed, "#demo-step-btn")
    def _handle_demo_step(self) -> None:
        self.demo_simulator.step()
        self._refresh_demo_view()

    @on(Button.Pressed, "#demo-reset-btn")
    def _handle_demo_reset(self) -> None:
        self._stop_demo_timer()
        scenario_val = DemoScenario(str(self.query_one("#demo-scenario-select", Select).value))
        self.demo_simulator.reset(scenario_val)
        self._refresh_demo_view()

    @on(Button.Pressed, "#config-load-btn")
    def _handle_config_load(self) -> None:
        csv_raw = self.query_one("#config-csv-input", Input).value.strip()
        rules_raw = self.query_one("#config-rules-input", Input).value.strip()
        if not csv_raw or not rules_raw:
            self.query_one("#config-feedback", Static).update(
                f"[{COLOR_CRITICAL}]Both CSV path and Rules JSON path are required.[/]"
            )
            return
        ok = self.load_from_paths(Path(csv_raw), Path(rules_raw))
        feedback = self.query_one("#config-feedback", Static)
        if ok:
            feedback.update(f"[{COLOR_HEALTHY}]Files loaded and evaluated successfully.[/]")
        else:
            feedback.update(f"[{COLOR_CRITICAL}]{self.last_error}[/]")

    def _export_from_tui(self, fmt: str) -> None:
        feedback = self.query_one("#config-feedback", Static)
        if self.bundle is None:
            feedback.update(f"[{COLOR_CRITICAL}]Load CSV and rules before exporting a report.[/]")
            return
        out_path = Path(f"disk_monitor_report.{fmt}")
        try:
            export_report(out_path, "full", fmt, self.bundle, self.snapshots_by_host)
        except MonitorError as exc:
            feedback.update(f"[{COLOR_CRITICAL}]Export failed: {exc}[/]")
            return
        feedback.update(f"[{COLOR_HEALTHY}]Exported full report to {out_path.resolve()}[/]")

    @on(Button.Pressed, "#export-json-btn")
    def _handle_export_json(self) -> None:
        self._export_from_tui("json")

    @on(Button.Pressed, "#export-csv-btn")
    def _handle_export_csv(self) -> None:
        self._export_from_tui("csv")

    @on(Button.Pressed, "#export-pdf-btn")
    def _handle_export_pdf(self) -> None:
        self._export_from_tui("pdf")


def run_tui(argv: list[str] | None = None) -> int:
    """Parse optional TUI launcher arguments and start the Textual app."""
    parser = argparse.ArgumentParser(
        prog="run_tui.py",
        description="Launch the Server Disk Capacity Monitor Terminal UI.",
    )
    parser.add_argument("--csv", type=Path, default=None, help="Optional initial CSV snapshot file.")
    parser.add_argument("--rules", type=Path, default=None, help="Optional initial JSON rules file.")
    args = parser.parse_args(argv)

    app = DiskMonitorTUI(csv_path=args.csv, rules_path=args.rules)
    app.run()
    return 0
