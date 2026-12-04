"""Scrollable list of event cards, in the style of mobile ticketing apps.

Each card shows the same information the old table did -- title, category,
venue, start time, status -- laid out as:

    ┌──────┬──────────────────────────────────┬───┐
    │ DEC  │ CONCERT                          │   │
    │  12  │ Drake                            │ › │
    │ SAT  │ Crypto.com Arena                 │   │
    │      │ Sat · 8:00 PM                    │   │
    └──────┴──────────────────────────────────┴───┘
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime

import customtkinter as ctk

# (light, dark) colour pairs
CARD = ("#FFFFFF", "#363636")
CARD_HOVER = ("#F3F6FA", "#3E3E3E")
ACCENT = ("#3B8ED0", "#1F6AA5")
DATE_BG = ("#E8F1FA", "#1E2F40")
DATE_FG = ("#1F6AA5", "#7FB8EA")
TEXT = ("#1A1A1A", "#EDEDED")
MUTED = ("gray40", "gray62")
DIM = ("gray60", "gray45")

CATEGORY_COLORS = {  # text colour for the category label
    "concert": ("#8A3FD1", "#C08CF2"),
    "sports": ("#1E8E4E", "#5CCB8A"),
    "conference": ("#C26A00", "#F0A04B"),
}
STATUS_BADGES = {  # non-scheduled statuses get a badge
    "completed": ("Completed", ("gray80", "gray30"), ("gray25", "gray80")),
    "cancelled": ("Cancelled", ("#F8D7D7", "#5A2323"), ("#A12A2A", "#F2A0A0")),
    "postponed": ("Postponed", ("#FCEBCB", "#5A4318"), ("#8A5A00", "#F2C46B")),
}


def _time(dt: datetime) -> str:
    return dt.strftime("%I:%M %p").lstrip("0")


class EventCard(ctk.CTkFrame):
    def __init__(self, master, event: dict, on_click: Callable[[], None]) -> None:
        super().__init__(master, fg_color=CARD, corner_radius=12, border_width=2, border_color=CARD)
        self.event = event
        self._selected = False
        self._hover = False

        start = datetime.fromisoformat(event["start_time"])
        end = datetime.fromisoformat(event["end_time"])
        status = (event.get("status") or "").lower()
        past = status in ("completed", "cancelled")
        self.grid_columnconfigure(1, weight=1)

        # --- date block ---
        date = ctk.CTkFrame(self, fg_color=DATE_BG, corner_radius=10, width=64, height=84)
        date.grid(row=0, column=0, padx=(10, 12), pady=10, sticky="ns")
        date.grid_propagate(False)
        date.grid_columnconfigure(0, weight=1)
        date.grid_rowconfigure((0, 4), weight=1)
        fg = DIM if past else DATE_FG
        ctk.CTkLabel(date, text=start.strftime("%b").upper(), text_color=fg, height=16,
                     font=ctk.CTkFont(size=12, weight="bold")).grid(row=1, column=0)
        ctk.CTkLabel(date, text=str(start.day), text_color=fg if past else TEXT, height=30,
                     font=ctk.CTkFont(size=26, weight="bold")).grid(row=2, column=0)
        ctk.CTkLabel(date, text=start.strftime("%a").upper(), text_color=MUTED, height=16,
                     font=ctk.CTkFont(size=11)).grid(row=3, column=0)

        # --- details ---
        info = ctk.CTkFrame(self, fg_color="transparent")
        info.grid(row=0, column=1, sticky="nsew", pady=10)
        info.grid_columnconfigure(0, weight=1)

        top = ctk.CTkFrame(info, fg_color="transparent")
        top.grid(row=0, column=0, sticky="ew")
        category = (event.get("category") or "").lower()
        ctk.CTkLabel(top, text=category.upper(), height=18, font=ctk.CTkFont(size=11, weight="bold"),
                     text_color=CATEGORY_COLORS.get(category, MUTED)).pack(side="left")
        if status in STATUS_BADGES:
            label, bg, text_fg = STATUS_BADGES[status]
            ctk.CTkLabel(top, text=f"  {label}  ", height=18, corner_radius=8, fg_color=bg, text_color=text_fg,
                         font=ctk.CTkFont(size=11, weight="bold")).pack(side="left", padx=(8, 0))
        # view count from the Redis trending set; hidden while 0 (or Redis off)
        self.views_label = ctk.CTkLabel(top, text="", height=18, text_color=MUTED, font=ctk.CTkFont(size=12))
        self.views_label.pack(side="right", padx=(0, 4))
        self.set_views(event.get("viewed") or 0)

        ctk.CTkLabel(info, text=event["title"], anchor="w", justify="left", height=26,
                     text_color=MUTED if past else TEXT,
                     font=ctk.CTkFont(size=17, weight="bold")).grid(row=1, column=0, sticky="ew")
        ctk.CTkLabel(info, text=event.get("venue_name", ""), anchor="w", height=18, text_color=MUTED,
                     font=ctk.CTkFont(size=13)).grid(row=2, column=0, sticky="ew")

        when = f"{start.strftime('%a')} · {_time(start)}"
        days = (end.date() - start.date()).days + 1
        if days > 1:
            when += f"  –  {end.strftime('%a, %b')} {end.day} ({days} days)"
        ctk.CTkLabel(info, text=when, anchor="w", height=18, text_color=MUTED,
                     font=ctk.CTkFont(size=13)).grid(row=3, column=0, sticky="ew")

        # --- chevron ---
        ctk.CTkLabel(self, text="›", text_color=DIM, font=ctk.CTkFont(size=28)).grid(
            row=0, column=2, padx=(4, 16)
        )

        # Make the whole card clickable / hoverable, including every child.
        self._bind_all(self, on_click)

    def set_views(self, views: int) -> None:
        self.views_label.configure(text=f"👁 {views:,} view{'s' if views != 1 else ''}" if views else "")

    def _bind_all(self, widget, on_click: Callable[[], None]) -> None:
        widget.bind("<Button-1>", lambda _: on_click(), add="+")
        widget.bind("<Enter>", lambda _: self._set_hover(True), add="+")
        widget.bind("<Leave>", lambda _: self._set_hover(False), add="+")
        try:
            widget.configure(cursor="hand2")
        except Exception:  # noqa: BLE001 - some CTk widgets don't accept cursor
            pass
        # CTk widgets already forward .bind() to their internal tk canvas/label,
        # so only recurse into CTk children -- binding the internals too would
        # fire every click twice.
        for child in widget.winfo_children():
            if isinstance(child, ctk.CTkBaseClass):
                self._bind_all(child, on_click)

    def _set_hover(self, hover: bool) -> None:
        self._hover = hover
        self._refresh()

    def set_selected(self, selected: bool) -> None:
        self._selected = selected
        self._refresh()

    def _refresh(self) -> None:
        self.configure(
            fg_color=CARD_HOVER if (self._hover or self._selected) else CARD,
            border_color=ACCENT if self._selected else (CARD_HOVER if self._hover else CARD),
        )


class EventCardList(ctk.CTkScrollableFrame):
    """Drop-in replacement for the events table: clear(), add(), selected(), select()."""

    def __init__(
        self, master, on_select: Callable[[], None], on_reselect: Callable[[], None] | None = None
    ) -> None:
        # Match the tab background explicitly: with "transparent" the cards'
        # rounded corners get painted black.
        bg = ctk.ThemeManager.theme["CTkFrame"]["fg_color"]
        super().__init__(master, fg_color=bg, corner_radius=0)
        self.grid_columnconfigure(0, weight=1)
        self._on_select = on_select
        self._on_reselect = on_reselect
        self._cards: dict[str, EventCard] = {}
        self._selected: str | None = None
        self._empty: ctk.CTkLabel | None = None

    def clear(self) -> None:
        for child in self.winfo_children():
            child.destroy()
        self._cards.clear()
        self._selected = None
        self._empty = None

    def add(self, iid: str, event: dict) -> None:
        card = EventCard(self, event, on_click=lambda: self._clicked(iid))
        card.grid(row=len(self._cards), column=0, sticky="ew", padx=(0, 8), pady=(0, 10))
        self._cards[iid] = card

    def show_empty(self, text: str = "No events found.") -> None:
        if not self._cards and self._empty is None:
            self._empty = ctk.CTkLabel(self, text=text, text_color=MUTED)
            self._empty.grid(row=0, column=0, pady=40)

    def selected(self) -> str | None:
        return self._selected

    def set_views(self, iid: str, views: int) -> None:
        if iid in self._cards:
            self._cards[iid].set_views(views)

    def _clicked(self, iid: str) -> None:
        if iid == self._selected and self._on_reselect:
            self._on_reselect()
        else:
            self.select(iid)

    def select(self, iid: str) -> None:
        """Select a card and fire on_select (no-op if it's already selected)."""
        if iid == self._selected or iid not in self._cards:
            return
        if self._selected in self._cards:
            self._cards[self._selected].set_selected(False)
        self._selected = iid
        self._cards[iid].set_selected(True)
        self._on_select()
