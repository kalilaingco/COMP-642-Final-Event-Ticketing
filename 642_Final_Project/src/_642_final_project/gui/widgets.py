"""Shared GUI pieces: colours, formatting helpers, and the styled ttk table."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from tkinter import ttk

import customtkinter as ctk
from customtkinter.windows.widgets.scaling import ScalingTracker

# (light, dark) pairs, matching CTk's own palette
COLORS = {
    "table_bg": ("#FFFFFF", "#242424"),
    "table_fg": ("#1A1A1A", "#DCE4EE"),
    "heading_bg": ("#E5E5E5", "#2B2B2B"),
    "selected": ("#3B8ED0", "#1F6AA5"),
    "muted": ("gray40", "gray60"),
    "ok": ("#2E9E5B", "#3FBF73"),
    "off": ("gray55", "gray45"),
    "error": ("#D64545", "#E05A5A"),
}


def _fmt_dt(value: str) -> str:
    return datetime.fromisoformat(value).strftime("%b %d, %Y  %I:%M %p")


def _money(value) -> str:
    return f"${Decimal(str(value)):,.2f}"


def _mode_color(pair: tuple[str, str]) -> str:
    return pair[1] if ctk.get_appearance_mode() == "Dark" else pair[0]


def _style_tables(root: ctk.CTk) -> None:
    """(Re)apply Treeview colors for the current light/dark mode.

    Row height is in pixels, so scale it by CTk's DPI factor like CTk widgets.
    """
    scale = ScalingTracker.get_widget_scaling(root)
    style = ttk.Style(root)
    style.theme_use("clam")
    bg, fg = _mode_color(COLORS["table_bg"]), _mode_color(COLORS["table_fg"])
    head, sel = _mode_color(COLORS["heading_bg"]), _mode_color(COLORS["selected"])
    style.configure(
        "Treeview",
        background=bg,
        fieldbackground=bg,
        foreground=fg,
        rowheight=int(30 * scale),
        borderwidth=0,
        font=("Segoe UI", 12),
    )
    style.map("Treeview", background=[("selected", sel)], foreground=[("selected", "white")])
    style.configure(
        "Treeview.Heading",
        background=head,
        foreground=fg,
        relief="flat",
        font=("Segoe UI", 12, "bold"),
        padding=(int(6 * scale), int(6 * scale)),
    )
    style.map("Treeview.Heading", background=[("active", head)])
    style.layout("Treeview", [("Treeview.treearea", {"sticky": "nswe"})])  # drop the border

    # Tighter variant for the ticket-type table in the side column.
    style.configure("Compact.Treeview", rowheight=int(26 * scale))
    style.configure("Compact.Treeview.Heading", padding=(int(6 * scale), int(3 * scale)))
    style.layout("Compact.Treeview", [("Treeview.treearea", {"sticky": "nswe"})])


class DataTable(ctk.CTkFrame):
    """A Treeview with headings and a CTk scrollbar inside a rounded frame."""

    def __init__(
        self, master, columns: dict[str, int], anchors: dict[str, str] | None = None, compact: bool = False
    ):
        super().__init__(master, fg_color=COLORS["table_bg"], corner_radius=8)
        anchors = anchors or {}
        self.tree = ttk.Treeview(
            self,
            columns=list(columns),
            show="headings",
            selectmode="browse",
            style="Compact.Treeview" if compact else "Treeview",
        )
        for col, width in columns.items():
            self.tree.heading(col, text=col.replace("_", " ").title(), anchor=anchors.get(col, "w"))
            self.tree.column(col, width=width, minwidth=40, anchor=anchors.get(col, "w"))
        # small requested height: CTkScrollbar defaults to 200px, which would
        # stretch short tables; pack(fill="y") still sizes it to the tree.
        self.scroll = ctk.CTkScrollbar(self, command=self.tree.yview, height=16)
        self.tree.configure(yscrollcommand=self.scroll.set)
        self.tree.pack(side="left", fill="both", expand=True, padx=(6, 0), pady=6)
        self.scroll.pack(side="right", fill="y", padx=2, pady=6)

    def clear(self) -> None:
        self.tree.delete(*self.tree.get_children())

    def selected(self) -> str | None:
        sel = self.tree.selection()
        return sel[0] if sel else None

    def fit_rows(self, max_rows: int) -> None:
        """Make the table exactly as tall as its rows; show the scrollbar only beyond max_rows."""
        rows = len(self.tree.get_children())
        self.tree.configure(height=max(1, min(rows, max_rows)))
        if rows > max_rows:
            if not self.scroll.winfo_manager():
                self.scroll.pack(side="right", fill="y", padx=2, pady=6, before=self.tree)
        else:
            self.scroll.pack_forget()
