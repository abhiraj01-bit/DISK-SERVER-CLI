"""Reusable CustomTkinter widgets: tooltips, compact KPI cards, and sortable tables."""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable, Sequence
from tkinter import ttk
from typing import Any

import customtkinter as ctk

from disk_monitor.gui.theme import ThemePalette


class ToolTip:
    """Lightweight hover tooltip for Tkinter/CustomTkinter widgets."""

    def __init__(self, widget: tk.Misc, text: str) -> None:
        self.widget = widget
        self.text = text
        self._tip_window: tk.Toplevel | None = None
        widget.bind("<Enter>", self._show, add="+")
        widget.bind("<Leave>", self._hide, add="+")
        widget.bind("<ButtonPress>", self._hide, add="+")

    def _show(self, _event: tk.Event[Any] | None = None) -> None:
        if self._tip_window is not None or not self.text:
            return
        x = self.widget.winfo_rootx() + 18
        y = self.widget.winfo_rooty() + self.widget.winfo_height() + 6
        tw = tk.Toplevel(self.widget)
        tw.wm_overrideredirect(True)
        tw.wm_geometry(f"+{x}+{y}")
        label = tk.Label(
            tw,
            text=self.text,
            justify="left",
            background="#292D2A",
            foreground="#E8E8DF",
            relief="solid",
            borderwidth=1,
            padx=8,
            pady=4,
            font=("Segoe UI", 9),
        )
        label.pack()
        self._tip_window = tw

    def _hide(self, _event: tk.Event[Any] | None = None) -> None:
        if self._tip_window is not None:
            self._tip_window.destroy()
            self._tip_window = None


class KPICard(ctk.CTkFrame):
    """Compact enterprise metric card with title, primary value, and subtitle."""

    def __init__(self, master: Any, title: str, tooltip: str = "", **kwargs: Any) -> None:
        super().__init__(master, corner_radius=6, border_width=1, **kwargs)
        self.title_label = ctk.CTkLabel(
            self,
            text=title,
            font=ctk.CTkFont(size=11, weight="bold"),
            anchor="w",
        )
        self.title_label.pack(fill="x", padx=12, pady=(8, 2))

        self.value_label = ctk.CTkLabel(
            self,
            text="0",
            font=ctk.CTkFont(size=20, weight="bold"),
            anchor="w",
        )
        self.value_label.pack(fill="x", padx=12, pady=(0, 2))

        self.sub_label = ctk.CTkLabel(
            self,
            text="",
            font=ctk.CTkFont(size=10),
            anchor="w",
        )
        self.sub_label.pack(fill="x", padx=12, pady=(0, 8))

        if tooltip:
            ToolTip(self, tooltip)

    def set_data(self, value: str, subtitle: str = "", value_color: str | None = None) -> None:
        self.value_label.configure(text=value)
        self.sub_label.configure(text=subtitle)
        if value_color is not None:
            self.value_label.configure(text_color=value_color)

    def apply_palette(self, palette: ThemePalette, default_value_color: str | None = None) -> None:
        self.configure(fg_color=palette.bg_card, border_color=palette.border)
        self.title_label.configure(text_color=palette.text_secondary)
        self.sub_label.configure(text_color=palette.text_secondary)
        self.value_label.configure(text_color=default_value_color or palette.text_primary)


class SortableTreeTable(ctk.CTkFrame):
    """Themed ttk.Treeview wrapper with column sorting and row selection."""

    def __init__(
        self,
        master: Any,
        columns: Sequence[tuple[str, str, int]],
        on_select: Callable[[str], None] | None = None,
        style_prefix: str = "Monitor",
    ) -> None:
        super().__init__(master, corner_radius=6, border_width=1)
        self._columns = list(columns)
        self._on_select = on_select
        self._style_name = f"{style_prefix}.Treeview"
        self._sort_reverse: dict[str, bool] = {}

        col_ids = [c[0] for c in self._columns]
        self.tree = ttk.Treeview(
            self,
            columns=col_ids,
            show="headings",
            selectmode="browse",
            style=self._style_name,
        )
        vsb = ttk.Scrollbar(self, orient="vertical", command=self.tree.yview)
        hsb = ttk.Scrollbar(self, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)

        for col_id, heading, width in self._columns:
            self.tree.heading(
                col_id,
                text=heading,
                command=lambda c=col_id: self._sort_by_column(c),
            )
            self.tree.column(col_id, width=width, minwidth=60, anchor="w")

        self.tree.grid(row=0, column=0, sticky="nsew", padx=(4, 0), pady=(4, 0))
        vsb.grid(row=0, column=1, sticky="ns", pady=(4, 0))
        hsb.grid(row=1, column=0, sticky="ew", padx=(4, 0))
        self.grid_rowconfigure(0, weight=1)
        self.grid_columnconfigure(0, weight=1)

        if self._on_select is not None:
            self.tree.bind("<<TreeviewSelect>>", self._handle_select)

    def _handle_select(self, _event: tk.Event[Any]) -> None:
        if self._on_select is None:
            return
        selected = self.tree.selection()
        if selected:
            self._on_select(selected[0])

    def _sort_by_column(self, col_id: str) -> None:
        items = [(self.tree.set(iid, col_id), iid) for iid in self.tree.get_children("")]
        reverse = self._sort_reverse.get(col_id, False)

        def _sort_key(pair: tuple[str, str]) -> tuple[int, float | str]:
            raw = pair[0].strip().rstrip("%").replace(" GB/d", "").replace(" GB", "").replace("d", "")
            try:
                return (0, float(raw))
            except ValueError:
                return (1, pair[0].lower())

        items.sort(key=_sort_key, reverse=reverse)
        for idx, (_val, iid) in enumerate(items):
            self.tree.move(iid, "", idx)
        self._sort_reverse[col_id] = not reverse

    def clear(self) -> None:
        for iid in self.tree.get_children(""):
            self.tree.delete(iid)

    def insert_row(self, iid: str, values: Sequence[Any], tags: tuple[str, ...] = ()) -> None:
        self.tree.insert("", "end", iid=iid, values=list(values), tags=tags)

    def apply_palette(self, palette: ThemePalette) -> None:
        self.configure(fg_color=palette.bg_card, border_color=palette.border)
        style = ttk.Style()
        style.theme_use("clam")
        style.configure(
            self._style_name,
            background=palette.table_bg,
            foreground=palette.table_fg,
            fieldbackground=palette.table_bg,
            borderwidth=0,
            rowheight=26,
            font=("Segoe UI", 9),
        )
        style.configure(
            f"{self._style_name}.Heading",
            background=palette.table_heading_bg,
            foreground=palette.text_primary,
            relief="flat",
            font=("Segoe UI", 9, "bold"),
        )
        style.map(
            self._style_name,
            background=[("selected", palette.table_selected)],
            foreground=[("selected", "#ffffff")],
        )
        self.tree.tag_configure("Critical", foreground=palette.critical)
        self.tree.tag_configure("critical", foreground=palette.critical)
        self.tree.tag_configure("Warning", foreground=palette.warning)
        self.tree.tag_configure("warning", foreground=palette.warning)
        self.tree.tag_configure("Healthy", foreground=palette.healthy)
        self.tree.tag_configure("info", foreground=palette.info)

