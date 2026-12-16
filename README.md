<div align="center">

# Server Disk Capacity Monitor

**Production-Grade Disk & Inode Telemetry, Forecasting, Anomaly Detection & Simulation Suite**

[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![Tests](https://img.shields.io/badge/pytest-73%20passing-466F50?style=flat-square)](#8-testing--verification)
[![Interfaces](https://img.shields.io/badge/Interfaces-CLI%20%7C%20TUI%20%7C%20GUI-8C7A4E?style=flat-square)](#3-quick-start-commands)
[![Core CLI](https://img.shields.io/badge/Core%20CLI-Zero%20External%20Deps-292D2A?style=flat-square)](#2-installation-from-git)

*One shared Python backend powering three synchronized interfaces: an assessment-compliant CLI, an industrial-graphite Textual TUI, and a Dark/Warm-Light CustomTkinter Desktop GUI.*

[Architecture](#1-shared-architecture) · [Setup from Git](#2-installation-from-git) · [Commands](#3-quick-start-commands) · [Visual Tour](#4-visual-interface-guide) · [Formulas](#5-rules-statistics--forecasting-formulas) · [Functions API](#6-module--function-reference) · [Testing](#8-testing--verification)

</div>

---

## Highlights at a Glance

| Capability | Details | Available In |
| :--- | :--- | :--- |
| **4 Assessment Rules** | `utilization_pct`, `daily_growth_gb`, `days_to_full`, `inode_divergence` with out-of-order date sorting | CLI · TUI · GUI |
| **Noise Suppression** | `always`, `first_trigger`, `hysteresis` (`recovery_threshold`), and `streak_days` per `(host, rule_id)` | CLI · TUI · GUI |
| **Explainable Alerts** | 7-point structured explanation: server, rule, observed vs threshold, trigger reason, and suggested action | TUI · GUI · `--explain` |
| **Z-Score Anomaly Detection** | Moving average + standard deviation + Z-score (`> 2.0` default); safe handling for zero variance & short history | TUI · GUI |
| **Capacity Forecasting** | Linear positive-growth estimator for days-to-full, projected date, and **7 / 15 / 30-day** utilization horizons | TUI · GUI · Reports |
| **What-If Simulator** | Temporary side-by-side capacity & growth simulation (never modifies original CSV or JSON files) | TUI · GUI |
| **Live Demo Mode** | 6-server synthetic fleet (`sim-*`) with 5 scenarios, `Start` / `Pause` / `Resume` / `Step +1d` / `Reset` | TUI · GUI |
| **Reports & Theme** | Export `alerts`, `servers`, `analytics`, `forecasts`, or `full` reports to **CSV / JSON / PDF**; Dark & Warm-Light GUI | CLI · TUI · GUI |

---

## 1. Shared Architecture

Every interface imports the **exact same pure-Python backend**. Rule evaluation, validation, anomaly math, and forecasting live in one place with zero duplicated business logic.

```mermaid
flowchart LR
    CSV["disk_usage.csv\n(Any date order)"] --> CL["csv_loader.py\nSchema + Date Sort"]
    JSON["rules.json\n(Array or {rules})"] --> RL["rules_loader.py\nValidation + Safe Save"]

    CL --> EV["evaluator.py\n4 Rules + Hysteresis + Streaks"]
    RL --> EV

    CL --> AN["analytics.py\nHealth + Z-Score Anomalies"]
    CL --> FC["forecasting.py\n7 / 15 / 30-Day Estimates"]
    EV --> EX["explanations.py\n7-Point Alert Guidance"]
    EV --> AN

    AN --> CLI["alerts.py\nOriginal CLI"]
    AN --> TUI["run_tui.py\nTextual TUI"]
    AN --> GUI["run_gui.py\nCustomTkinter GUI"]

    FC --> TUI
    FC --> GUI
    EX --> TUI
    EX --> GUI
    SIM["simulation.py\nWhat-If + Live Demo"] --> TUI
    SIM --> GUI
    AN --> REP["report_generator.py\nCSV / JSON / PDF"]
    REP --> CLI
    REP --> TUI
    REP --> GUI
```

### Project Directory Layout

```text
DISKCLI/
├── alerts.py                     # Original CLI entrypoint (stdlib only)
├── run_tui.py                    # Terminal UI launcher (Textual)
├── run_gui.py                    # Desktop GUI launcher (CustomTkinter + Matplotlib)
├── pyproject.toml                # Pytest configuration
├── requirements.txt              # TUI, GUI, charting, PDF & test packages
├── examples/
│   ├── disk_usage.csv            # Sample out-of-order multi-host snapshots
│   └── rules.json                # Sample rule configuration
├── disk_monitor/
│   ├── models.py                 # Dataclasses, Enums & validation exceptions
│   ├── validation.py             # Shared UTF-8 & finite numeric checks
│   ├── csv_loader.py             # CSV parser, bounds checks, per-host date sorting
│   ├── rules_loader.py           # JSON schema validation & atomic rule saving
│   ├── evaluator.py              # Core 4-rule evaluation engine
│   ├── formatter.py              # Deterministic CLI output & summary formatting
│   ├── explanations.py           # 7-point structured alert explanations
│   ├── analytics.py              # Fleet/host health & Z-score anomaly detection
│   ├── forecasting.py            # Linear positive-growth 7/15/30-day forecasts
│   ├── simulation.py             # What-if calculator & Live Demo fleet generator
│   ├── report_generator.py       # CSV, JSON, and PDF report exporter
│   ├── cli.py                    # CLI argument parser & runner
│   ├── tui/                      # Textual TUI (app.py, styles.tcss)
│   └── gui/                      # CustomTkinter GUI (app.py, charts.py, theme.py, widgets.py)
└── tests/                        # 73 automated pytest unit & integration tests
```

---

## 2. Installation from Git

> **Note:** The original CLI (`python alerts.py disk_usage.csv rules.json`) runs using **Python 3.11+ standard library only**. Install `requirements.txt` for the TUI, GUI, Matplotlib charts, PDF exports, and `pytest`.

### Windows (PowerShell)

```powershell
# 1. Clone the repository and enter the folder
git clone <your-repo-url>
cd DISKCLI

# 2. Create and activate a Python 3.11+ virtual environment
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# 3. Install dependencies for TUI, GUI, charts, PDF export, and tests
python -m pip install -r requirements.txt
```
*(If PowerShell blocks activation scripts, run `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass` first.)*

### Linux / macOS (Bash)

```bash
git clone <your-repo-url>
cd DISKCLI
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

---

## 3. Quick-Start Commands

### A. Original CLI (Assessment Entrypoint)

```powershell
# Exact required assessment command (deterministic output sorted by date, then rule ID)
python alerts.py examples/disk_usage.csv examples/rules.json
```

Optional CLI enhancement flags (never required; omitting them preserves exact assessment output):

```powershell
# Include fleet summary, severity/metric details, and rule breakdown
python alerts.py examples/disk_usage.csv examples/rules.json --summary --verbose --explain

# Export full monitoring report directly from CLI (.json, .csv, or .pdf)
python alerts.py examples/disk_usage.csv examples/rules.json --export report.pdf

# Check version
python alerts.py --version
```

### B. Interactive Terminal UI (TUI)

Runs in Windows PowerShell, Windows Terminal, and Linux/macOS terminals:

```powershell
# Auto-loads examples/disk_usage.csv and examples/rules.json
python run_tui.py

# Or launch with your own CSV and JSON files
python run_tui.py --csv path\to\disk_usage.csv --rules path\to\rules.json
```

### C. Desktop Graphical UI (GUI)

```powershell
# Auto-loads examples/disk_usage.csv and examples/rules.json
python run_gui.py

# Or launch with your own CSV and JSON files
python run_gui.py --csv path\to\disk_usage.csv --rules path\to\rules.json
```

---

## 4. Visual Interface Guide

### Terminal UI (TUI) Screen Map & Keyboard Shortcuts

```text
+------------------------------------------------------------------------------------+
| DISK CAPACITY MONITOR // INFRASTRUCTURE TELEMETRY CONSOLE                          |
| [1] Dashboard  [2] Servers  [3] Alerts  [4] Analytics  [5] Config  [6] Help  [7] What-If  [8] Demo |
+------------------------------------------------------------------------------------+
| TOTAL SERVERS: 4   | HEALTHY: 1 | WARNING: 1 | CRITICAL: 2 | ACTIVE ALERTS: 4      |
| AVG UTIL: 60.1%    | TOTAL USED: 3220.0 GB / 6000 GB       | AVAILABLE: 2780.0 GB  |
+------------------------------------------------------------------------------------+
| CAPACITY UTILIZATION & FORECASTS                                                   |
| HOST           CAPACITY                         INODE   EST FULL  STATUS           |
| ---------------------------------------------------------------------------------- |
| archive-01     [━━━━━─────────────────]  22.0%   23.0%    156.0d  HEALTHY          |
| cache-01       [━━━━━─────────────────]  23.0%   88.0%     48.1d  WARNING          |
| db-01          [━━━━━━━━━━━━━━━━━━━━──]  96.0%   55.0%      0.6d  CRITICAL         |
| web-01         [━━━━━━━━━━━━━━━━━━────]  84.0%   52.0%      1.9d  CRITICAL         |
+------------------------------------------------------------------------------------+
```

| Key | Action | View / Behavior |
| :---: | :--- | :--- |
| `1` | **Dashboard** | Fleet metric strips, terminal capacity bars, servers at risk, recent alerts |
| `2` | **Servers** | Sortable server table (`Enter` opens **Server Details** history + forecasts modal) |
| `3` | **Alerts** | Filter by Host, Date, Severity, Rule Type (`Enter` opens **7-Point Alert Explanation**) |
| `4` | **Analytics** | Configurable Z-score anomaly detection + 7/15/30-day forecasts + alert frequencies |
| `5` | **Config** | Load new CSV/JSON paths, toggle rule `enabled` (`Enter`), export JSON/CSV/PDF |
| `6` / `?` | **Help** | Keyboard shortcuts, rule formulas, and health threshold reference |
| `7` | **What-If** | Interactive temporary what-if calculator (Original vs Simulated runway) |
| `8` | **Demo** | Live synthetic 6-server fleet demo (`Start`, `Pause`, `Resume`, `Step +1d`, `Reset`) |
| `r` / `q` | **Reload / Quit** | Reload active CSV & JSON files (`r`) or exit console (`q`) |

### Desktop GUI Pages & Controls

```text
+-------------------+----------------------------------------------------------------+
| DISK MONITOR      |  Page Title                   [ Dark | Light ] [Dashboard] [Reload] |
| ----------------- +----------------------------------------------------------------+
| > Dashboard       |  8 Fleet KPI Cards  +  Servers Requiring Attention Table       |
|   Servers         |  +  Embedded Host Storage Comparison Chart                     |
|   Analytics       |                                                                |
|   Anomalies & Fc  |  • Servers: Click any row -> ServerDetailDialog                |
|   Alert Center    |  • Analytics: 6 Matplotlib charts + Host/Date filters + Zoom   |
|   What-If Sim     |  • Anomalies & Forecasts: Z-score config + 7/15/30d horizons   |
|   Live Demo       |  • Alert Center: Search/filters + 7-Point Explanation panel    |
|   CSV & Rules     |  • CSV & Rules Import: Browse + Pandas preview + validation    |
|   Rule Management |  • Rule Management: Full visual editor + safe atomic JSON save |
|   Reports         |  • Reports: Export CSV / JSON / PDF for any report type        |
|                   |                                                                |
| [Switch Light/Dk] |  Top bar includes [Dark | Light] switch (Graphite / Warm-Light)|
+-------------------+----------------------------------------------------------------+
```

---

## 5. Rules, Statistics & Forecasting Formulas

### Core Assessment Rules (Unchanged Semantics)

| Rule Type | Trigger Condition | Hysteresis Recovery | Purpose |
| :--- | :--- | :--- | :--- |
| `utilization_pct` | `(used_gb / total_gb) * 100 >= threshold` | `<= recovery_threshold` | Detect high disk block consumption |
| `daily_growth_gb` | `(used[t] - used[t-1]) / delta_days >= threshold` | `<= recovery_threshold` | Catch sudden daily write spikes |
| `days_to_full` | `free_gb / daily_growth_gb <= threshold` (`0` if full) | `>= recovery_threshold` | Warn before disk exhaustion |
| `inode_divergence` | `inode_pct - utilization_pct >= threshold` | `<= recovery_threshold` | Catch small-file inode exhaustion |

### Statistical Anomaly Detection (Separate from Rules)

- **Moving Mean**: $\mu = \frac{1}{N}\sum x_k$ over trailing baseline transitions (default `min_history=3`, `window_size=7`).
- **Standard Deviation**: $\sigma = \sqrt{\frac{1}{N}\sum (x_k - \mu)^2}$.
- **Z-Score**: $Z = \frac{g_{\text{current}} - \mu}{\sigma}$ — flags unusual growth when $Z > Z_{\text{threshold}}$ (default `2.0`).
- **Edge Cases**: Safely skips Z-score division when $\sigma = 0$ and flags `Insufficient Data` when fewer than 4 transitions exist.

### Linear Capacity Forecasting (Estimates Only)

- **Average Daily Growth**: $\text{Total Positive Storage Growth} \div \text{Observed Day Span}$.
- **Estimated Days Until Full**: $\text{Remaining Capacity} \div \text{Average Daily Growth}$ (only when growth $> 0$; returns `0` when full and `Stable` when growth $\le 0$).
- **Horizons**: Projects **7-day**, **15-day**, and **30-day** utilization, clearly labeled as linear estimates.

---

## 6. Module & Function Reference

| Module | Key Classes & Functions | Responsibility |
| :--- | :--- | :--- |
| `disk_monitor.models` | `Snapshot`, `Rule`, `Alert`, `RuleType`, `TriggerMode`, `Severity`, `HealthStatus`, `HealthThresholds`, `HostSummary`, `FleetSummary` | Immutable domain models & exceptions (`InputValidationError`, `MonitorError`) |
| `disk_monitor.validation` | `read_utf8_text`, `parse_finite_float`, `parse_positive_int` | Shared UTF-8 file checks and strict numeric bounds (rejects `bool`/`NaN`/`Inf`) |
| `disk_monitor.csv_loader` | `load_snapshots` | Strict CSV schema/domain validation, duplicate `(host, date)` rejection, date sorting |
| `disk_monitor.rules_loader` | `load_rules`, `validate_rule_payload`, `rule_to_dict`, `save_rules` | JSON rule validation & atomic JSON writing preserving `[...]` or `{"rules": [...]}` |
| `disk_monitor.evaluator` | `evaluate_rules`, `evaluate_rules_with_state` | Evaluates enabled rules with `always` / `first_trigger` / `hysteresis` & `streak_days` |
| `disk_monitor.explanations` | `explain_alert`, `format_alert_explanation_text`, `AlertExplanation` | Generates 7-point human-readable alert explanations & remediation steps |
| `disk_monitor.analytics` | `build_analytics_bundle`, `classify_host_health`, `compute_host_summary`, `compute_host_series`, `compute_moving_mean_std`, `compute_z_score`, `detect_host_growth_anomalies`, `detect_fleet_anomalies` | Fleet/host telemetry aggregation, independent health status, and Z-score anomaly detection |
| `disk_monitor.forecasting` | `forecast_host_capacity`, `forecast_fleet`, `CapacityForecast`, `HorizonProjection` | Positive-growth linear exhaustion estimator and 7/15/30-day projections |
| `disk_monitor.simulation` | `run_what_if_simulation`, `WhatIfResult`, `DemoScenario`, `LiveDemoSimulator`, `default_demo_rules` | In-memory What-If calculator & 6-server synthetic Live Demo engine |
| `disk_monitor.report_generator` | `export_report` | Exports `alerts`, `servers`, `analytics`, `forecasts`, or `full` reports to CSV, JSON, or PDF |
| `disk_monitor.formatter` | `format_alerts`, `format_verbose_alerts`, `format_summary`, `format_rule_explanation` | Deterministic CLI text formatting |
| `disk_monitor.cli` | `build_parser`, `run`, `main` | CLI entrypoint wiring (`alerts.py`) |
| `disk_monitor.tui.app` | `DiskMonitorTUI`, `ServerDetailsScreen`, `AlertExplanationScreen`, `run_tui` | Textual terminal console (`run_tui.py`) |
| `disk_monitor.gui.app` | `DiskMonitorGUI`, `ServerDetailDialog`, `run_gui` | CustomTkinter desktop application (`run_gui.py`) |
| `disk_monitor.gui.charts` | `render_chart`, `CHART_TYPES` | Renders all 6 interactive Matplotlib telemetry charts |
| `disk_monitor.gui.theme` | `DARK_PALETTE`, `LIGHT_PALETTE`, `get_palette` | Graphite Dark & Warm-Light theme palettes |
| `disk_monitor.gui.widgets` | `KPICard`, `SortableTreeTable`, `ToolTip` | Reusable GUI cards, sortable tables, and hover tooltips |

---

## 7. Input Formats

**CSV (`examples/disk_usage.csv`)** — Required headers: `date,host,used_gb,total_gb,inode_pct` (`YYYY-MM-DD`, out-of-order dates allowed; duplicate `(host, date)` rejected).

```csv
date,host,used_gb,total_gb,inode_pct
2026-12-05,web-01,840,1000,52.0
2026-12-01,web-01,710,1000,44.0
```

**JSON (`examples/rules.json`)** — Accepts `[...]` or `{"rules": [...]}`:

```json
[
  {
    "id": "util-high-hyst",
    "type": "utilization_pct",
    "threshold": 80,
    "mode": "hysteresis",
    "recovery_threshold": 75,
    "streak_days": 1,
    "severity": "warning",
    "description": "High disk space utilization with hysteresis recovery"
  }
]
```

---

## 8. Testing & Verification

Run the entire **73-test** `pytest` suite (backend, CLI, analytics, forecasting, Z-score edge cases, simulations, TUI, and GUI):

```powershell
pytest -v
```

Run targeted test files:

```powershell
pytest -v tests/test_csv_loader.py tests/test_rules_loader.py tests/test_evaluator.py tests/test_cli.py
pytest -v tests/test_analytics_and_reports.py tests/test_advanced_features.py
pytest -v tests/test_tui.py tests/test_gui.py
```

---

## 9. Known Limitations & AI Usage Disclosure

- **Known Limitations**:
  - Capacity forecasts use a linear projection from positive daily storage growth; sudden workload spikes or manual cleanups alter actual exhaustion dates.
  - PDF report generation requires `fpdf2` (included in `requirements.txt`); CSV and JSON exports use only Python's standard library.
  - Designed for offline daily snapshot CSV analysis and interview/demo simulation rather than live SSH/daemon polling.
- **AI Usage Disclosure**:
  - AI coding assistance was used during architecture planning, boilerplate generation, TUI/GUI layout implementation, documentation, and automated test expansion. All rule semantics, formulas, outputs, and interfaces were verified by running the full `pytest` suite (`73 passed`) and executing the CLI, TUI, and GUI directly.
