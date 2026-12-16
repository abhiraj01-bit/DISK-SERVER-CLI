"""Industrial Graphite (Dark) and Warm-Light color tokens for the Desktop GUI."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ThemePalette:
    """Muted, high-contrast enterprise palette (no neon, blue/purple, or gradients)."""

    bg_app: str
    bg_sidebar: str
    bg_card: str
    bg_card_alt: str
    border: str
    text_primary: str
    text_secondary: str
    accent: str
    accent_hover: str
    accent_fg: str
    healthy: str
    warning: str
    critical: str
    info: str
    table_bg: str
    table_fg: str
    table_heading_bg: str
    table_selected: str
    chart_bg: str
    chart_grid: str
    series_colors: tuple[str, ...]


DARK_PALETTE = ThemePalette(
    bg_app="#202321",
    bg_sidebar="#292D2A",
    bg_card="#303530",
    bg_card_alt="#383E38",
    border="#414640",
    text_primary="#E8E8DF",
    text_secondary="#A5AAA1",
    accent="#B8A77A",
    accent_hover="#9F8F64",
    accent_fg="#202321",
    healthy="#83A58A",
    warning="#C5A36A",
    critical="#C77D70",
    info="#A5AAA1",
    table_bg="#202321",
    table_fg="#E8E8DF",
    table_heading_bg="#292D2A",
    table_selected="#414640",
    chart_bg="#292D2A",
    chart_grid="#414640",
    series_colors=("#B8A77A", "#83A58A", "#C77D70", "#C5A36A", "#93A39B", "#B39B84"),
)

LIGHT_PALETTE = ThemePalette(
    bg_app="#F2F0E9",
    bg_sidebar="#E8E5DC",
    bg_card="#FAF8F3",
    bg_card_alt="#E1DDD3",
    border="#CCC8BC",
    text_primary="#222522",
    text_secondary="#5B6058",
    accent="#8C7A4E",
    accent_hover="#74643E",
    accent_fg="#FAF8F3",
    healthy="#466F50",
    warning="#9B7537",
    critical="#A34F43",
    info="#5B6058",
    table_bg="#FAF8F3",
    table_fg="#222522",
    table_heading_bg="#E8E5DC",
    table_selected="#8C7A4E",
    chart_bg="#FAF8F3",
    chart_grid="#D8D4C8",
    series_colors=("#8C7A4E", "#466F50", "#A34F43", "#9B7537", "#5F6F69", "#7D6854"),
)


def get_palette(mode: str) -> ThemePalette:
    """Return palette for 'Dark' (Graphite) or 'Light' (Warm-Light) mode."""
    return LIGHT_PALETTE if mode.lower() == "light" else DARK_PALETTE
