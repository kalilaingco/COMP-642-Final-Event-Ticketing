"""Panel showing an event's MongoDB document (top of the Browse Events side column).

Documents differ by category, so known fields get tailored sections and
anything else falls back to a generic renderer -- new fields added in Mongo
still show up without code changes.
"""

from __future__ import annotations

import re
import tkinter as tk
from collections.abc import Callable
from typing import Any

import customtkinter as ctk

MUTED = ("gray40", "gray60")
CARD = ("gray92", "gray20")
CHIP = ("#D6E6F5", "#1F3A55")
STAR = ("#D99A00", "#F2B705")
WRAP = 330  # label wrap width in (unscaled) px

# Already shown in the header / main window, or rendered specially.
SKIP_KEYS = {"viewed", "eventId", "venueId", "title", "category", "startTime", "endTime", "status", "tags", "reviews"}
# Preferred section order; anything else follows alphabetically.
SECTION_ORDER = [
    "performers", "speakers", "teams", "schedule",
    "concertDetails", "conferenceDetails", "gameDetails", "gameStats",
]
TITLE_KEYS = ("name", "session", "title")


def _humanize(key: str) -> str:
    """camelCase / snake_case -> 'Title Case'."""
    words = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", key).replace("_", " ").split()
    return " ".join(w[0].upper() + w[1:] for w in words)


def _fmt(value: Any) -> str:
    if value is None or value == "":
        return "—"
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, list):
        return ", ".join(_fmt(v) for v in value) or "—"
    if isinstance(value, dict):
        return "; ".join(f"{_humanize(k)}: {_fmt(v)}" for k, v in value.items())
    return str(value)


def _stars(rating: Any) -> str:
    try:
        r = max(0, min(5, round(float(rating))))
    except (TypeError, ValueError):
        return ""
    return "★" * r + "☆" * (5 - r)


class EventDetailsView(ctk.CTkScrollableFrame):
    """Scrollable event details. `meta` lines (venue, date from PostgreSQL) go under the title."""

    def __init__(self, master, **kwargs) -> None:
        super().__init__(master, corner_radius=0, fg_color="transparent", **kwargs)
        self.h1 = ctk.CTkFont(size=19, weight="bold")
        self.h2 = ctk.CTkFont(size=15, weight="bold")
        self.bold = ctk.CTkFont(weight="bold")
        self.small = ctk.CTkFont(size=12)

        self.body = self
        self.grid_columnconfigure(0, weight=1)
        self._row = 0

    # ---------- public API ----------

    def show_message(self, title: str, message: str, meta: str = "") -> None:
        self._clear()
        self._text(title, font=self.h1, pady=(12, 0))
        if meta:
            self._text(meta, text_color=MUTED)
        self._text(message, text_color=MUTED, pady=(10, 2))

    def show_document(
        self,
        doc: dict[str, Any],
        meta: str = "",
        review_action: tuple[str, Callable[[], None]] | None = None,
        review_note: str = "",
    ) -> None:
        """review_action: (button text, callback) shown under Reviews; review_note: a muted line instead."""
        self._clear()
        self._header(doc, meta)

        overview = {k: v for k, v in doc.items() if k not in SKIP_KEYS and not isinstance(v, (dict, list))}
        if overview:
            self._section("Overview")
            self._key_values(overview)

        sections = [k for k, v in doc.items() if k not in SKIP_KEYS and isinstance(v, (dict, list))]
        sections.sort(key=lambda k: (SECTION_ORDER.index(k) if k in SECTION_ORDER else len(SECTION_ORDER), k))
        for key in sections:
            self._section(_humanize(key))
            value = doc[key]
            if key == "schedule":
                self._schedule(value)
            elif isinstance(value, dict):
                self._key_values(value)
            else:
                self._list(value)

        self._reviews(doc.get("reviews") or [], review_action, review_note)
        self._parent_canvas.yview_moveto(0)

    # ---------- building blocks ----------

    def _clear(self) -> None:
        for child in self.body.winfo_children():
            child.destroy()
        self._row = 0

    def _place(self, widget: tk.Widget, pady=(0, 2), padx=12) -> None:
        widget.grid(row=self._row, column=0, sticky="ew", padx=padx, pady=pady)
        self._row += 1

    def _text(self, text: str, parent=None, pady=(0, 2), **kw) -> ctk.CTkLabel:
        lbl = ctk.CTkLabel(parent or self.body, text=text, anchor="w", justify="left", wraplength=WRAP, **kw)
        if parent is None:
            self._place(lbl, pady=pady)
        return lbl

    def _section(self, title: str) -> None:
        self._text(title, font=self.h2, pady=(16, 4))

    def _card(self) -> ctk.CTkFrame:
        card = ctk.CTkFrame(self.body, fg_color=CARD, corner_radius=8)
        card.grid_columnconfigure(0, weight=1)
        self._place(card, pady=(0, 6))
        return card

    def _header(self, doc: dict[str, Any], meta: str) -> None:
        self._text(doc.get("title", "Untitled event"), font=self.h1, pady=(12, 0))
        sub = " · ".join(_humanize(str(doc[k])) for k in ("category", "status") if doc.get(k))
        for line in (meta, sub):
            if line:
                self._text(line, text_color=MUTED)
        tags = doc.get("tags") or []
        if tags:
            self._chips(tags)

    def _chips(self, tags: list[str]) -> None:
        """Tag chips, wrapped into rows by approximate text length."""
        rows, current, width = [], [], 0
        for tag in tags:
            w = len(str(tag)) + 4
            if current and width + w > 46:
                rows.append(current)
                current, width = [], 0
            current.append(str(tag))
            width += w
        if current:
            rows.append(current)
        for row_tags in rows:
            row = ctk.CTkFrame(self.body, fg_color="transparent")
            self._place(row, pady=(4, 0))
            for tag in row_tags:
                ctk.CTkLabel(row, text=tag, fg_color=CHIP, corner_radius=10, height=24, font=self.small).pack(
                    side="left", padx=(0, 6), ipadx=6
                )

    def _key_values(self, data: dict[str, Any]) -> None:
        card = self._card()
        for i, (k, v) in enumerate(data.items()):
            ctk.CTkLabel(card, text=_humanize(k), text_color=MUTED, anchor="w").grid(
                row=i, column=0, sticky="w", padx=(12, 8), pady=2
            )
            ctk.CTkLabel(card, text=_fmt(v), anchor="e", justify="right", wraplength=190).grid(
                row=i, column=1, sticky="e", padx=(0, 12), pady=2
            )
        card.grid_configure(ipady=4)

    def _list(self, items: list[Any]) -> None:
        if not items:
            self._text("None listed", text_color=MUTED)
            return
        for item in items:
            card = self._card()
            if not isinstance(item, dict):
                self._text(_fmt(item), parent=card).grid(row=0, column=0, sticky="ew", padx=12, pady=8)
                continue
            title_key = next((k for k in TITLE_KEYS if k in item), None)
            row = 0
            if title_key:
                self._text(_fmt(item[title_key]), parent=card, font=self.bold).grid(
                    row=0, column=0, sticky="ew", padx=12, pady=(8, 0)
                )
                row = 1
            rest = [f"{_humanize(k)}: {_fmt(v)}" for k, v in item.items() if k != title_key]
            if rest:
                self._text("\n".join(rest), parent=card, text_color=MUTED).grid(
                    row=row, column=0, sticky="ew", padx=12, pady=(0, 8)
                )
            elif title_key:
                card.grid_rowconfigure(1, minsize=8)

    def _schedule(self, days: list[dict[str, Any]]) -> None:
        for day in days:
            card = self._card()
            heading = f"Day {day.get('day', '?')}" + (f" — {day['date']}" if day.get("date") else "")
            self._text(heading, parent=card, font=self.bold).grid(row=0, column=0, sticky="ew", padx=12, pady=(8, 2))
            for i, s in enumerate(day.get("sessions") or [], start=1):
                text = f"{s.get('time', '')}   {s.get('session', '')}"
                if s.get("topic"):
                    text += f"\n          {s['topic']}"
                self._text(text, parent=card).grid(row=i, column=0, sticky="ew", padx=12, pady=1)
            card.grid_rowconfigure(len(day.get("sessions") or []) + 1, minsize=8)

    def _reviews(
        self,
        reviews: list[dict[str, Any]],
        action: tuple[str, Callable[[], None]] | None = None,
        note: str = "",
    ) -> None:
        ratings = [r["rating"] for r in reviews if isinstance(r.get("rating"), (int, float))]
        title = "Reviews"
        if ratings:
            avg = sum(ratings) / len(ratings)
            title += f"   {_stars(avg)}  {avg:.1f} ({len(ratings)})"
        self._section(title)
        if action:
            text, command = action
            button = ctk.CTkButton(self.body, text=text, width=160, height=30, command=command)
            button.grid(row=self._row, column=0, sticky="w", padx=12, pady=(0, 8))
            self._row += 1
        elif note:
            self._text(note, text_color=MUTED, font=self.small, pady=(0, 6))
        if not reviews:
            self._text("No reviews yet.", text_color=MUTED)
            return
        for r in reviews:
            card = self._card()
            top = ctk.CTkFrame(card, fg_color="transparent")
            top.grid(row=0, column=0, sticky="ew", padx=12, pady=(8, 0))
            ctk.CTkLabel(top, text=r.get("userName") or f"User {r.get('userId')}", font=self.bold).pack(side="left")
            if r.get("reviewType"):
                ctk.CTkLabel(top, text=f"  {_humanize(r['reviewType'])}", text_color=MUTED, font=self.small).pack(
                    side="left"
                )
            ctk.CTkLabel(top, text=_stars(r.get("rating")), text_color=STAR).pack(side="right")
            self._text(r.get("comment") or "", parent=card).grid(row=1, column=0, sticky="ew", padx=12, pady=(2, 8))
