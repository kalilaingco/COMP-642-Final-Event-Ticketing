"""Admin Dashboard: ticket sales, ticket inventory, and event management.

Shown in place of "My Orders" when the ADMIN user is selected. Every call goes
to the API's /admin routes with the admin's user id (X-User-Id header).
"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import datetime
from decimal import Decimal, InvalidOperation
from tkinter import messagebox

import customtkinter as ctk

from .client import ApiClient, ApiError
from .widgets import COLORS, DataTable, _fmt_dt, _mode_color, _money

VIEWS = ["Sales", "Revenue", "Inventory", "Customers", "Manage Events"]
CUSTOMER_SORTS = {"Most tickets": "total_tickets", "Most paid": "total_paid"}
CATEGORIES = {"Concert": "concert", "Conference": "conference", "Sports": "sports"}
STATUSES = {"Scheduled": "scheduled", "Postponed": "postponed", "Cancelled": "cancelled", "Completed": "completed"}
DT_FORMAT = "%Y-%m-%d %H:%M"
LOW_STOCK = 0.10  # flag ticket types with <= 10% left

EVENT_TAB, DETAILS_TAB = "Event & Tickets", "Details (MongoDB)"
# Starting points for a category's MongoDB details, shaped like the existing documents.
DETAIL_TEMPLATES = {
    "concert": {
        "performers": [{"name": "", "role": "Headliner", "genres": []}],
        "concertDetails": {"performanceType": "", "audience": ""},
    },
    "conference": {
        "conferenceDetails": {"durationDays": 1, "format": "In-Person", "topics": []},
        "speakers": [{"name": "", "organization": "", "topics": []}],
        "schedule": [{"day": 1, "date": "", "sessions": [{"time": "", "session": "", "topic": ""}]}],
    },
    "sports": {
        "sport": "",
        "league": "",
        "teams": [{"name": "", "role": "Team"}, {"name": "", "role": "Team"}],
        "gameDetails": {"matchup": "", "gameType": "Regular Season", "durationMinutes": 0},
        "gameStats": {"finalScore": None, "winner": None},
    },
}

STOCK_COLORS = {"soldout": ("#C62828", "#EF7070"), "low": ("#B26A00", "#F0A04B")}


class AdminDashboard(ctk.CTkFrame):
    def __init__(
        self,
        master,
        api: ApiClient,
        admin_id: Callable[[], int | None],
        on_events_changed: Callable[[], None],
        heading_font: ctk.CTkFont,
    ) -> None:
        super().__init__(master, fg_color="transparent")
        self.api = api
        self.admin_id = admin_id
        self.on_events_changed = on_events_changed
        self.events: dict[str, dict] = {}  # tree iid -> event (Manage Events)
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(2, weight=1)

        top = ctk.CTkFrame(self, fg_color="transparent")
        top.grid(row=0, column=0, sticky="ew", pady=(4, 6))
        self.view = ctk.CTkSegmentedButton(top, values=VIEWS, command=lambda _: self.show())
        self.view.set("Sales")
        self.view.pack(side="left")
        ctk.CTkButton(top, text="⟳", width=32, command=self.show).pack(side="right")

        # row 1: a summary line, plus per-view controls on the right
        bar = ctk.CTkFrame(self, fg_color="transparent")
        bar.grid(row=1, column=0, sticky="ew", pady=(0, 8))
        self.summary = ctk.CTkLabel(bar, text="", font=heading_font, anchor="w")
        self.summary.pack(side="left")
        self.event_buttons = ctk.CTkFrame(bar, fg_color="transparent")
        ctk.CTkButton(self.event_buttons, text="+ New Event", width=110, command=self.new_event).pack(
            side="left", padx=(0, 6)
        )
        ctk.CTkButton(self.event_buttons, text="Edit", width=80, command=self.edit_event).pack(side="left", padx=(0, 6))
        ctk.CTkButton(
            self.event_buttons, text="Delete", width=80, command=self.delete_event,
            fg_color=COLORS["error"], hover_color=("#B03030", "#B84040"),
        ).pack(side="left")

        # Revenue: Q7 min/max revenue filter
        self.revenue_filter = ctk.CTkFrame(bar, fg_color="transparent")
        ctk.CTkLabel(self.revenue_filter, text="Revenue  $").pack(side="left")
        self.min_revenue = ctk.CTkEntry(self.revenue_filter, width=90, placeholder_text="min")
        self.min_revenue.pack(side="left")
        ctk.CTkLabel(self.revenue_filter, text=" to $").pack(side="left")
        self.max_revenue = ctk.CTkEntry(self.revenue_filter, width=90, placeholder_text="max")
        self.max_revenue.pack(side="left", padx=(0, 6))
        for entry in (self.min_revenue, self.max_revenue):
            entry.bind("<Return>", lambda _: self._load_revenue())
        ctk.CTkButton(self.revenue_filter, text="Filter", width=64, command=self._load_revenue).pack(
            side="left", padx=(0, 4)
        )
        ctk.CTkButton(self.revenue_filter, text="Clear", width=56, fg_color="gray50", hover_color="gray40",
                      command=self._clear_revenue_filter).pack(side="left")

        # Customers: Q6 sort order
        self.customer_sort = ctk.CTkSegmentedButton(
            bar, values=list(CUSTOMER_SORTS), command=lambda _: self._load_customers()
        )
        self.customer_sort.set("Most tickets")

        self.controls = {
            "Revenue": self.revenue_filter,
            "Customers": self.customer_sort,
            "Manage Events": self.event_buttons,
        }

        self.tables = {
            "Sales": DataTable(
                self,
                {"event": 220, "category": 95, "date": 170, "status": 95, "orders": 65, "sold": 110,
                 "sold_%": 70, "revenue": 110},
                anchors={"orders": "center", "sold": "e", "sold_%": "e", "revenue": "e"},
            ),
            "Inventory": DataTable(
                self,
                {"event": 210, "ticket": 120, "price": 85, "total": 70, "sold": 70, "remaining": 90, "stock": 90},
                anchors={"price": "e", "total": "e", "sold": "e", "remaining": "e", "stock": "center"},
            ),
            "Manage Events": DataTable(
                self,
                {"id": 50, "title": 230, "category": 100, "venue": 170, "start": 170, "status": 100},
                anchors={"id": "center"},
            ),
            "Customers": DataTable(
                self,
                {"rank": 60, "customer": 260, "tickets": 110, "total_paid": 140, "avg_per_ticket": 140},
                anchors={"rank": "center", "tickets": "e", "total_paid": "e", "avg_per_ticket": "e"},
            ),
        }
        self.tables["Manage Events"].tree.bind("<Double-1>", lambda _: self.edit_event())

        # Revenue view: Q7 events-by-revenue on top, Q8 monthly revenue below.
        revenue = ctk.CTkFrame(self, fg_color="transparent")
        revenue.grid_columnconfigure(0, weight=1)
        revenue.grid_rowconfigure(1, weight=3)
        revenue.grid_rowconfigure(3, weight=2)
        section = ctk.CTkFont(size=14, weight="bold")
        ctk.CTkLabel(revenue, text="Revenue by event", font=section, anchor="w").grid(row=0, column=0, sticky="w")
        self.tables["Revenue"] = DataTable(
            revenue, {"rank": 60, "event": 360, "revenue": 140}, anchors={"rank": "center", "revenue": "e"}
        )
        self.tables["Revenue"].grid(row=1, column=0, sticky="nsew", pady=(2, 10))
        self.monthly_title = ctk.CTkLabel(revenue, text="Monthly revenue", font=section, anchor="w")
        self.monthly_title.grid(row=2, column=0, sticky="w")
        self.tables["Monthly"] = DataTable(
            revenue, {"month": 140, "revenue": 140, "share": 300}, anchors={"revenue": "e"}
        )
        self.tables["Monthly"].grid(row=3, column=0, sticky="nsew", pady=(2, 0))

        # What fills row 2 for each view.
        self.panels = {name: self.tables[name] for name in ("Sales", "Inventory", "Customers", "Manage Events")}
        self.panels["Revenue"] = revenue

    # ---------- views ----------

    def show(self) -> None:
        """Load and show the selected view."""
        name = self.view.get()
        for key, panel in self.panels.items():
            if key == name:
                panel.grid(row=2, column=0, sticky="nsew")
            else:
                panel.grid_remove()
        for key, control in self.controls.items():
            if key == name:
                control.pack(side="right")
            else:
                control.pack_forget()
        {
            "Sales": self._load_sales,
            "Revenue": self._load_revenue,
            "Inventory": self._load_inventory,
            "Customers": self._load_customers,
            "Manage Events": self._load_events,
        }[name]()

    def _uid(self) -> int | None:
        uid = self.admin_id()
        if uid is None:
            self.summary.configure(text="No ADMIN account (admin@tickets.com) in the users table.")
        return uid

    def _fail(self, e: ApiError) -> None:
        self.summary.configure(text=f"Couldn't load: {str(e)[:90]}")

    def _load_sales(self) -> None:
        table = self.tables["Sales"]
        table.clear()
        if (uid := self._uid()) is None:
            return
        try:
            report = self.api.admin_sales(uid)
        except ApiError as e:
            return self._fail(e)
        self.summary.configure(
            text=f"{_money(report['total_revenue'])} revenue  ·  {report['total_tickets_sold']:,} tickets  ·  "
            f"{report['total_orders']:,} orders"
        )
        for r in report["events"]:
            pct = f"{r['tickets_sold'] / r['capacity']:.0%}" if r["capacity"] else "—"
            table.tree.insert(
                "", "end",
                values=(r["title"], r["category"].title(), _fmt_dt(r["start_time"]), r["status"].title(),
                        r["orders"], f"{r['tickets_sold']:,} / {r['capacity']:,}", pct, _money(r["revenue"])),
            )

    @staticmethod
    def _amount(entry: ctk.CTkEntry) -> Decimal | None:
        """A dollar amount from an entry; None when blank. Raises InvalidOperation if it isn't a number."""
        text = entry.get().strip().lstrip("$").replace(",", "")
        return Decimal(text) if text else None

    def _clear_revenue_filter(self) -> None:
        for entry in (self.min_revenue, self.max_revenue):
            entry.delete(0, "end")
        self.focus()  # bring the placeholders back
        self._load_revenue()

    def _load_revenue(self) -> None:
        """Q7 (events by revenue, optional min/max) and Q8 (monthly revenue)."""
        events, months = self.tables["Revenue"], self.tables["Monthly"]
        events.clear()
        months.clear()
        if (uid := self._uid()) is None:
            return
        try:
            lo, hi = self._amount(self.min_revenue), self._amount(self.max_revenue)
        except InvalidOperation:
            self.summary.configure(text="Revenue filter: enter amounts like 3000 or 2,500.50")
            return
        try:
            q7 = self.api.admin_report(uid, "high-revenue", min_revenue=lo, max_revenue=hi)["rows"]
            q8 = self.api.admin_report(uid, "monthly-revenue")["rows"]
        except ApiError as e:
            return self._fail(e)

        for rank, r in enumerate(q7, start=1):
            events.tree.insert("", "end", values=(f"#{rank}", r["title"], _money(r["revenue"])))
        shown = sum((Decimal(str(r["revenue"])) for r in q7), Decimal("0"))
        if lo is None and hi is None:
            scope = f"{len(q7)} events with sales"
        else:
            bounds = f"{_money(lo) if lo is not None else 'any'} – {_money(hi) if hi is not None else 'any'}"
            scope = f"{len(q7)} event{'s' if len(q7) != 1 else ''} in {bounds}"
        self.summary.configure(text=f"{scope}  ·  {_money(shown)}")

        total = sum((Decimal(str(m["revenue"])) for m in q8), Decimal("0"))
        best = max((Decimal(str(m["revenue"])) for m in q8), default=Decimal("0"))
        for m in q8:
            amount = Decimal(str(m["revenue"]))
            bar = "█" * max(1, round(20 * amount / best)) if best else ""
            share = f"{bar}  {amount / total:.0%}" if total else ""
            months.tree.insert(
                "", "end", values=(datetime.fromisoformat(m["month"]).strftime("%B %Y"), _money(amount), share)
            )
        self.monthly_title.configure(text=f"Monthly revenue  ·  {_money(total)} total")

    def _load_customers(self) -> None:
        """Q6: customers by tickets bought, or by total paid."""
        table = self.tables["Customers"]
        table.clear()
        if (uid := self._uid()) is None:
            return
        sort_by = CUSTOMER_SORTS[self.customer_sort.get()]
        try:
            rows = self.api.admin_report(uid, "customers", sort_by=sort_by)["rows"]
        except ApiError as e:
            return self._fail(e)
        for rank, r in enumerate(rows, start=1):
            paid = Decimal(str(r["total_paid"]))
            table.tree.insert(
                "", "end",
                values=(f"#{rank}", r["full_name"], f"{r['total_tickets']:,}", _money(paid),
                        _money(paid / r["total_tickets"]) if r["total_tickets"] else "—"),
            )
        tickets = sum(r["total_tickets"] for r in rows)
        self.summary.configure(text=f"{len(rows)} customers with purchases  ·  {tickets:,} tickets")

    def _load_inventory(self) -> None:
        table = self.tables["Inventory"]
        table.clear()
        for tag, pair in STOCK_COLORS.items():
            table.tree.tag_configure(tag, foreground=_mode_color(pair))
        if (uid := self._uid()) is None:
            return
        try:
            rows = self.api.admin_inventory(uid)
        except ApiError as e:
            return self._fail(e)
        sold_out = low = 0
        for r in rows:
            if r["remaining"] == 0:
                stock, tags = "Sold out", ("soldout",)
                sold_out += 1
            elif r["remaining"] <= r["quantity_total"] * LOW_STOCK:
                stock, tags = "Low", ("low",)
                low += 1
            else:
                stock, tags = "", ()
            table.tree.insert(
                "", "end", tags=tags,
                values=(r["event_title"], r["name"], _money(r["price"]), f"{r['quantity_total']:,}",
                        f"{r['quantity_sold']:,}", f"{r['remaining']:,}", stock),
            )
        remaining = sum(r["remaining"] for r in rows)
        self.summary.configure(
            text=f"{len(rows)} ticket types  ·  {remaining:,} tickets left  ·  {sold_out} sold out  ·  {low} low"
        )

    def _load_events(self) -> None:
        table = self.tables["Manage Events"]
        table.clear()
        self.events.clear()
        try:
            events = self.api.events()
        except ApiError as e:
            return self._fail(e)
        self.summary.configure(text=f"{len(events)} events")
        for e in events:
            iid = str(e["event_id"])
            self.events[iid] = e
            table.tree.insert(
                "", "end", iid=iid,
                values=(e["event_id"], e["title"], e["category"].title(), e["venue_name"],
                        _fmt_dt(e["start_time"]), e["status"].title()),
            )

    # ---------- event actions ----------

    def _selected_event(self) -> dict | None:
        iid = self.tables["Manage Events"].selected()
        if iid is None:
            messagebox.showinfo("Manage events", "Select an event first.", parent=self)
            return None
        return self.events[iid]

    def _changed(self) -> None:
        self.show()
        self.on_events_changed()

    def new_event(self) -> None:
        if (uid := self._uid()) is not None:
            EventForm(self, self.api, uid, event=None, on_saved=self._changed)

    def edit_event(self) -> None:
        event = self._selected_event()
        if event is not None and (uid := self._uid()) is not None:
            EventForm(self, self.api, uid, event=event, on_saved=self._changed)

    def delete_event(self) -> None:
        event = self._selected_event()
        if event is None or (uid := self._uid()) is None:
            return
        if not messagebox.askyesno(
            "Delete event",
            f"Delete '{event['title']}' and its ticket types?\n\nThis can't be undone.",
            icon="warning", parent=self,
        ):
            return
        try:
            self.api.admin_delete_event(uid, event["event_id"])
        except ApiError as e:
            messagebox.showerror("Delete failed", str(e), parent=self)
            return
        self._changed()


class EventForm(ctk.CTkToplevel):
    """Create or edit an event and its ticket types."""

    def __init__(self, master, api: ApiClient, admin_id: int, event: dict | None, on_saved: Callable[[], None]):
        super().__init__(master)
        self.api, self.admin_id, self.event, self.on_saved = api, admin_id, event, on_saved
        self.title("Edit Event" if event else "New Event")
        self.geometry("680x700")
        self.minsize(620, 600)
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(0, weight=1)
        self.ticket_rows: list[dict] = []

        try:
            venues = api.venues()
            ticket_types = api.ticket_types(event["event_id"]) if event else []
        except ApiError as e:
            messagebox.showerror("Event", f"Couldn't load form data.\n\n{e}", parent=master)
            self.destroy()
            return
        self.venues = {f"{v['name']} ({v['city']})": v["venue_id"] for v in venues}

        # MongoDB content. For an existing event, only send it back if it loaded,
        # so a MongoDB outage can't wipe the document's details on save.
        self.content: dict | None = {"tags": [], "details": {}, "review_count": 0}
        content_error = ""
        if event:
            try:
                self.content = api.admin_event_content(admin_id, event["event_id"])
            except ApiError as e:
                self.content, content_error = None, str(e)

        self.tabs = ctk.CTkTabview(self)
        self.tabs.grid(row=0, column=0, sticky="nsew", padx=12, pady=(4, 0))
        self._build_event_tab(self.tabs.add(EVENT_TAB))
        self._build_details_tab(self.tabs.add(DETAILS_TAB), content_error)

        buttons = ctk.CTkFrame(self, fg_color="transparent")
        buttons.grid(row=1, column=0, sticky="e", padx=20, pady=14)
        ctk.CTkButton(buttons, text="Cancel", width=100, fg_color="gray50", hover_color="gray40",
                      command=self.destroy).pack(side="left", padx=(0, 8))
        ctk.CTkButton(buttons, text="Save", width=120, command=self._save).pack(side="left")

        self._fill(event, ticket_types)
        self.transient(master.winfo_toplevel())
        self.after(150, self._make_modal)  # grab only once the window is visible

    def _build_event_tab(self, tab: ctk.CTkFrame) -> None:
        """PostgreSQL fields: title, category, venue, times, status, ticket types."""
        tab.grid_columnconfigure(1, weight=1)

        def label(row: int, text: str) -> None:
            ctk.CTkLabel(tab, text=text, anchor="w").grid(row=row, column=0, sticky="w", padx=(10, 10), pady=6)

        label(0, "Title")
        self.title_entry = ctk.CTkEntry(tab)
        self.title_entry.grid(row=0, column=1, sticky="ew", padx=(0, 10), pady=(8, 6))

        label(1, "Category")
        self.category = ctk.CTkSegmentedButton(tab, values=list(CATEGORIES), command=self._on_category_changed)
        self.category.grid(row=1, column=1, sticky="w", padx=(0, 10))

        label(2, "Venue")
        self.venue = ctk.CTkOptionMenu(tab, values=list(self.venues) or ["—"], dynamic_resizing=False)
        self.venue.grid(row=2, column=1, sticky="ew", padx=(0, 10))

        label(3, "Starts")
        self.start = ctk.CTkEntry(tab, placeholder_text="YYYY-MM-DD HH:MM")
        self.start.grid(row=3, column=1, sticky="ew", padx=(0, 10))
        label(4, "Ends")
        self.end = ctk.CTkEntry(tab, placeholder_text="YYYY-MM-DD HH:MM")
        self.end.grid(row=4, column=1, sticky="ew", padx=(0, 10))

        label(5, "Status")
        self.status = ctk.CTkOptionMenu(tab, values=list(STATUSES))
        self.status.grid(row=5, column=1, sticky="w", padx=(0, 10))

        ctk.CTkLabel(tab, text="Ticket types", font=ctk.CTkFont(size=15, weight="bold"), anchor="w").grid(
            row=6, column=0, columnspan=2, sticky="w", padx=10, pady=(14, 2)
        )
        head = ctk.CTkFrame(tab, fg_color="transparent")
        head.grid(row=7, column=0, columnspan=2, sticky="ew", padx=14)
        for text, width in (("Name", 190), ("Price ($)", 100), ("Quantity", 100), ("Sold", 60)):
            ctk.CTkLabel(head, text=text, width=width, anchor="w", text_color=COLORS["muted"]).pack(
                side="left", padx=(0, 8)
            )
        self.rows_frame = ctk.CTkScrollableFrame(tab, height=150)
        self.rows_frame.grid(row=8, column=0, columnspan=2, sticky="nsew", padx=10)
        tab.grid_rowconfigure(8, weight=1)
        ctk.CTkButton(tab, text="+ Add ticket type", width=140, command=self._add_row).grid(
            row=9, column=0, columnspan=2, sticky="w", padx=10, pady=(6, 4)
        )

    def _build_details_tab(self, tab: ctk.CTkFrame, error: str) -> None:
        """MongoDB event_content: tags and the category-specific fields."""
        tab.grid_columnconfigure(0, weight=1)
        tab.grid_rowconfigure(4, weight=1)
        muted = COLORS["muted"]

        ctk.CTkLabel(tab, text="Tags (comma-separated)", anchor="w").grid(row=0, column=0, sticky="w", padx=10, pady=(8, 2))
        self.tags_entry = ctk.CTkEntry(tab, placeholder_text="Live Music, Hip-Hop, Rap")
        self.tags_entry.grid(row=1, column=0, sticky="ew", padx=10)

        head = ctk.CTkFrame(tab, fg_color="transparent")
        head.grid(row=2, column=0, sticky="ew", padx=10, pady=(12, 0))
        ctk.CTkLabel(head, text="Details (JSON)", anchor="w").pack(side="left")
        ctk.CTkButton(head, text="Template", width=84, fg_color="gray50", hover_color="gray40",
                      command=self._reset_details).pack(side="right")
        ctk.CTkButton(head, text="Format", width=70, command=self._format_details).pack(side="right", padx=(0, 6))
        ctk.CTkLabel(
            tab, anchor="w", justify="left", text_color=muted, font=ctk.CTkFont(size=12),
            text="Category fields such as performers, speakers/schedule, or teams. Title, times, venue and "
                 "status come from the Event tab automatically.",
            wraplength=560,
        ).grid(row=3, column=0, sticky="ew", padx=10, pady=(0, 4))

        self.details_box = ctk.CTkTextbox(tab, font=ctk.CTkFont(family="Consolas", size=12), wrap="none")
        self.details_box.grid(row=4, column=0, sticky="nsew", padx=10)

        if self.content is None:
            note = f"Couldn't load MongoDB details, so they'll be left unchanged on save.\n{error}"
        else:
            n = self.content.get("review_count", 0)
            note = f"{n} customer review{'s' if n != 1 else ''} (kept as-is; not edited here)."
        ctk.CTkLabel(tab, text=note, anchor="w", justify="left", text_color=muted, font=ctk.CTkFont(size=12),
                     wraplength=560).grid(row=5, column=0, sticky="ew", padx=10, pady=(6, 6))
        if self.content is None:
            self.tags_entry.configure(state="disabled")
            self.details_box.configure(state="disabled")

    # ---- details helpers ----

    def _set_details(self, details: dict) -> None:
        self.details_box.delete("1.0", "end")
        self.details_box.insert("1.0", json.dumps(details, indent=2, ensure_ascii=False))

    def _details_text(self) -> str:
        return self.details_box.get("1.0", "end").strip()

    def _format_details(self) -> None:
        try:
            self._set_details(json.loads(self._details_text() or "{}"))
        except json.JSONDecodeError as e:
            messagebox.showerror("Details", f"Not valid JSON: {e}", parent=self)

    def _reset_details(self) -> None:
        if self._details_text() not in ("", "{}") and not messagebox.askyesno(
            "Details", "Replace the details with the empty template for this category?", parent=self
        ):
            return
        self._set_details(DETAIL_TEMPLATES[CATEGORIES[self.category.get()]])

    def _on_category_changed(self, label: str) -> None:
        """Swap in the new category's template if the details are still empty or an untouched template."""
        if self.content is None:
            return
        try:
            current = json.loads(self._details_text() or "{}")
        except json.JSONDecodeError:
            return
        if current == {} or current in DETAIL_TEMPLATES.values():
            self._set_details(DETAIL_TEMPLATES[CATEGORIES[label]])

    def _make_modal(self) -> None:
        if self.winfo_exists():
            self.grab_set()
            self.title_entry.focus_set()

    def _fill(self, event: dict | None, ticket_types: list[dict]) -> None:
        if event is None:
            self.category.set("Concert")
            self.status.set("Scheduled")
            self._add_row()
            self._set_details(DETAIL_TEMPLATES["concert"])
            return
        if self.content is not None:
            self.tags_entry.insert(0, ", ".join(self.content.get("tags") or []))
            self._set_details(self.content.get("details") or {})
        self.title_entry.insert(0, event["title"])
        self.category.set(next((k for k, v in CATEGORIES.items() if v == event["category"]), "Concert"))
        self.venue.set(next((k for k, v in self.venues.items() if v == event["venue_id"]), self.venue.get()))
        self.start.insert(0, datetime.fromisoformat(event["start_time"]).strftime(DT_FORMAT))
        self.end.insert(0, datetime.fromisoformat(event["end_time"]).strftime(DT_FORMAT))
        self.status.set(next((k for k, v in STATUSES.items() if v == event["status"]), "Scheduled"))
        for t in ticket_types:
            self._add_row(t)
        if not ticket_types:
            self._add_row()

    def _add_row(self, tt: dict | None = None) -> None:
        frame = ctk.CTkFrame(self.rows_frame, fg_color="transparent")
        frame.pack(fill="x", pady=2)
        name = ctk.CTkEntry(frame, width=190)
        price = ctk.CTkEntry(frame, width=100)
        qty = ctk.CTkEntry(frame, width=100)
        sold = (tt or {}).get("quantity_sold", 0)
        for w in (name, price, qty):
            w.pack(side="left", padx=(0, 8))
        ctk.CTkLabel(frame, text=str(sold), width=60, anchor="w").pack(side="left", padx=(0, 8))
        row = {"id": (tt or {}).get("ticket_type_id"), "sold": sold, "frame": frame, "name": name, "price": price,
               "qty": qty}
        remove = ctk.CTkButton(frame, text="✕", width=30, fg_color="gray50", hover_color="gray40",
                               command=lambda: self._remove_row(row))
        remove.pack(side="left")
        if sold:  # can't delete a ticket type people have bought
            remove.configure(state="disabled")
        if tt:
            name.insert(0, tt["name"])
            price.insert(0, str(tt["price"]))
            qty.insert(0, str(tt["quantity_total"]))
        self.ticket_rows.append(row)

    def _remove_row(self, row: dict) -> None:
        row["frame"].destroy()
        self.ticket_rows.remove(row)

    def _body(self) -> dict | None:
        """Read and check the form; shows an error and returns None if something is wrong."""
        def bad(msg: str) -> None:
            messagebox.showerror("Check the form", msg, parent=self)

        title = self.title_entry.get().strip()
        if not title:
            return bad("Title is required.")
        if self.venue.get() not in self.venues:
            return bad("Pick a venue.")
        try:
            start = datetime.strptime(self.start.get().strip(), DT_FORMAT)
            end = datetime.strptime(self.end.get().strip(), DT_FORMAT)
        except ValueError:
            return bad("Dates must look like 2027-03-15 19:30.")
        if end <= start:
            return bad("The end must be after the start.")
        if not self.ticket_rows:
            return bad("Add at least one ticket type.")

        tickets = []
        for r in self.ticket_rows:
            name = r["name"].get().strip()
            try:
                price = Decimal(r["price"].get().strip().lstrip("$").replace(",", ""))
                qty = int(r["qty"].get().strip().replace(",", ""))
            except (InvalidOperation, ValueError):
                return bad(f"Ticket type '{name or '?'}': price must be a number and quantity a whole number.")
            if not name:
                return bad("Every ticket type needs a name.")
            if price < 0 or qty <= 0:
                return bad(f"'{name}': price can't be negative and quantity must be at least 1.")
            if qty < r["sold"]:
                return bad(f"'{name}': {r['sold']} already sold, so quantity can't be lower than that.")
            tickets.append({"ticket_type_id": r["id"], "name": name, "price": str(price.quantize(Decimal("0.01"))),
                            "quantity_total": qty})
        content = None
        if self.content is not None:
            try:
                details = json.loads(self._details_text() or "{}")
            except json.JSONDecodeError as e:
                self.tabs.set(DETAILS_TAB)
                return bad(f"Details aren't valid JSON:\n{e}")
            if not isinstance(details, dict):
                self.tabs.set(DETAILS_TAB)
                return bad('Details must be a JSON object, i.e. wrapped in { }.')
            tags = [t.strip() for t in self.tags_entry.get().split(",") if t.strip()]
            content = {"tags": tags, "details": details}
        return {
            "content": content,
            "title": title,
            "category": CATEGORIES[self.category.get()],
            "venue_id": self.venues[self.venue.get()],
            "start_time": start.isoformat(),
            "end_time": end.isoformat(),
            "status": STATUSES[self.status.get()],
            "ticket_types": tickets,
        }

    def _save(self) -> None:
        body = self._body()
        if body is None:
            return
        try:
            if self.event:
                self.api.admin_update_event(self.admin_id, self.event["event_id"], body)
            else:
                self.api.admin_create_event(self.admin_id, body)
        except ApiError as e:
            if e.status == 503 and "was saved" in str(e):
                # PostgreSQL has it; only the MongoDB details failed. Close so a retry can't create it twice.
                messagebox.showwarning("Saved without details", str(e), parent=self)
            else:
                messagebox.showerror("Save failed", str(e), parent=self)
                return
        self.grab_release()
        self.destroy()
        self.on_saved()
