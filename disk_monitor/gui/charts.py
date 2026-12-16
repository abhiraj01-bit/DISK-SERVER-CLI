"""Interactive Matplotlib chart rendering for disk telemetry and forecasts."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from datetime import date

import matplotlib.dates as mdates
from matplotlib.axes import Axes
from matplotlib.figure import Figure

from disk_monitor.analytics import AnalyticsBundle, compute_host_series
from disk_monitor.gui.theme import ThemePalette
from disk_monitor.models import Snapshot

CHART_TYPES: tuple[str, ...] = (
    "Disk Utilization Over Time",
    "Storage Growth Over Time",
    "Host-wise Storage Comparison",
    "Inode Utilization Comparison",
    "Available Capacity Trends",
    "Predicted Days to Full",
)


def _style_axes(ax: Axes, palette: ThemePalette, title: str, ylabel: str) -> None:
    ax.set_facecolor(palette.chart_bg)
    ax.set_title(title, color=palette.text_primary, fontsize=11, fontweight="bold", pad=10)
    ax.set_ylabel(ylabel, color=palette.text_secondary, fontsize=9)
    ax.tick_params(colors=palette.text_secondary, labelsize=8)
    ax.grid(True, linestyle="--", linewidth=0.6, color=palette.chart_grid, alpha=0.8)
    for spine in ax.spines.values():
        spine.set_color(palette.border)


def _filter_snapshots(
    snapshots_by_host: Mapping[str, Sequence[Snapshot]],
    selected_host: str,
    start_date: date | None,
    end_date: date | None,
) -> dict[str, list[Snapshot]]:
    filtered: dict[str, list[Snapshot]] = {}
    for host, snaps in sorted(snapshots_by_host.items()):
        if selected_host != "All Hosts" and host != selected_host:
            continue
        kept = [
            s
            for s in snaps
            if (start_date is None or s.date >= start_date)
            and (end_date is None or s.date <= end_date)
        ]
        if kept:
            filtered[host] = kept
    return filtered


def render_chart(
    fig: Figure,
    chart_type: str,
    snapshots_by_host: Mapping[str, Sequence[Snapshot]],
    bundle: AnalyticsBundle | None,
    palette: ThemePalette,
    *,
    selected_host: str = "All Hosts",
    start_date: date | None = None,
    end_date: date | None = None,
) -> None:
    """Render one of the 6 monitoring charts into a Matplotlib Figure."""
    fig.clear()
    fig.set_facecolor(palette.chart_bg)
    ax = fig.add_subplot(111)

    if bundle is None or not snapshots_by_host:
        _style_axes(ax, palette, chart_type, "")
        ax.text(
            0.5,
            0.5,
            "No telemetry data loaded.",
            ha="center",
            va="center",
            color=palette.text_secondary,
            transform=ax.transAxes,
        )
        fig.tight_layout()
        return

    filtered = _filter_snapshots(snapshots_by_host, selected_host, start_date, end_date)
    if not filtered:
        _style_axes(ax, palette, chart_type, "")
        ax.text(
            0.5,
            0.5,
            "No snapshots match the active host/date filters.",
            ha="center",
            va="center",
            color=palette.text_secondary,
            transform=ax.transAxes,
        )
        fig.tight_layout()
        return

    if chart_type == "Disk Utilization Over Time":
        for idx, (host, snaps) in enumerate(filtered.items()):
            dates = [s.date for s in snaps]
            vals = [s.utilization_pct for s in snaps]
            color = palette.series_colors[idx % len(palette.series_colors)]
            ax.plot(dates, vals, marker="o", linewidth=1.8, markersize=4, color=color, label=host)
        ax.axhline(80, color=palette.warning, linestyle=":", linewidth=1.0, label="Warning 80%")
        ax.axhline(90, color=palette.critical, linestyle="--", linewidth=1.0, label="Critical 90%")
        ax.set_ylim(0, 105)
        _style_axes(ax, palette, "Disk Utilization Over Time (Actual)", "Utilization (%)")
        ax.xaxis.set_major_formatter(mdates.DateFormatter("%Y-%m-%d"))
        fig.autofmt_xdate(rotation=25)
        ax.legend(fontsize=8, facecolor=palette.bg_card, edgecolor=palette.border, labelcolor=palette.text_primary)

    elif chart_type == "Storage Growth Over Time":
        has_points = False
        for idx, (host, snaps) in enumerate(filtered.items()):
            series = compute_host_series(snaps)
            pts = [(p.date, p.daily_growth_gb) for p in series if p.daily_growth_gb is not None]
            if pts:
                has_points = True
                color = palette.series_colors[idx % len(palette.series_colors)]
                ax.plot(
                    [p[0] for p in pts],
                    [p[1] for p in pts],
                    marker="o",
                    linewidth=1.8,
                    markersize=4,
                    color=color,
                    label=host,
                )
        ax.axhline(0, color=palette.text_secondary, linewidth=0.8)
        _style_axes(ax, palette, "Daily Storage Growth Over Time (Actual)", "Growth (GB/day)")
        if has_points:
            ax.xaxis.set_major_formatter(mdates.DateFormatter("%Y-%m-%d"))
            fig.autofmt_xdate(rotation=25)
            ax.legend(fontsize=8, facecolor=palette.bg_card, edgecolor=palette.border, labelcolor=palette.text_primary)
        else:
            ax.text(
                0.5,
                0.5,
                "Need at least 2 snapshots per host to plot daily growth.",
                ha="center",
                va="center",
                color=palette.text_secondary,
                transform=ax.transAxes,
            )

    elif chart_type == "Host-wise Storage Comparison":
        hosts = list(filtered.keys())
        used = [filtered[h][-1].used_gb for h in hosts]
        free = [filtered[h][-1].free_gb for h in hosts]
        ax.bar(hosts, used, label="Used GB", color=palette.accent)
        ax.bar(hosts, free, bottom=used, label="Available GB", color=palette.healthy, alpha=0.72)
        _style_axes(ax, palette, "Host-wise Storage Comparison (Latest Snapshot)", "Capacity (GB)")
        ax.legend(fontsize=8, facecolor=palette.bg_card, edgecolor=palette.border, labelcolor=palette.text_primary)

    elif chart_type == "Inode Utilization Comparison":
        hosts = list(filtered.keys())
        inodes = [filtered[h][-1].inode_pct for h in hosts]
        disk_u = [filtered[h][-1].utilization_pct for h in hosts]
        x = list(range(len(hosts)))
        w = 0.36
        ax.bar([i - w / 2 for i in x], inodes, width=w, label="Inode %", color=palette.warning)
        ax.bar([i + w / 2 for i in x], disk_u, width=w, label="Disk %", color=palette.accent)
        ax.set_xticks(x)
        ax.set_xticklabels(hosts)
        ax.set_ylim(0, 105)
        _style_axes(ax, palette, "Inode vs Disk Utilization (Latest Snapshot)", "Percentage (%)")
        ax.legend(fontsize=8, facecolor=palette.bg_card, edgecolor=palette.border, labelcolor=palette.text_primary)

    elif chart_type == "Available Capacity Trends":
        for idx, (host, snaps) in enumerate(filtered.items()):
            color = palette.series_colors[idx % len(palette.series_colors)]
            ax.plot(
                [s.date for s in snaps],
                [s.free_gb for s in snaps],
                marker="o",
                linewidth=1.8,
                markersize=4,
                color=color,
                label=host,
            )
        _style_axes(ax, palette, "Available Capacity Trends (Actual)", "Free Space (GB)")
        ax.xaxis.set_major_formatter(mdates.DateFormatter("%Y-%m-%d"))
        fig.autofmt_xdate(rotation=25)
        ax.legend(fontsize=8, facecolor=palette.bg_card, edgecolor=palette.border, labelcolor=palette.text_primary)

    elif chart_type == "Predicted Days to Full":
        summaries = [
            h
            for h in bundle.hosts
            if h.host in filtered
            and h.estimated_days_to_full is not None
            and math.isfinite(h.estimated_days_to_full)
        ]
        _style_axes(ax, palette, "Predicted Days to Full (Linear Estimate)", "Estimated Days Remaining")
        if not summaries:
            ax.text(
                0.5,
                0.5,
                "No finite exhaustion forecasts (hosts are stable or single-snapshot).",
                ha="center",
                va="center",
                color=palette.text_secondary,
                transform=ax.transAxes,
            )
        else:
            hosts = [h.host for h in summaries]
            days = [min(h.estimated_days_to_full or 0.0, 365.0) for h in summaries]
            colors = [
                palette.critical if d <= 7 else (palette.warning if d <= 14 else palette.healthy)
                for d in days
            ]
            ax.bar(hosts, days, color=colors)
            ax.axhline(7, color=palette.critical, linestyle="--", linewidth=1.0, label="Critical (7d)")
            ax.axhline(14, color=palette.warning, linestyle=":", linewidth=1.0, label="Warning (14d)")
            ax.legend(fontsize=8, facecolor=palette.bg_card, edgecolor=palette.border, labelcolor=palette.text_primary)

    fig.tight_layout()

