"""CustomTkinter front end. All data comes from the FastAPI backend via ApiClient.

CustomTkinter has no table widget, so tables are ttk.Treeviews restyled to
match the current CTk appearance mode (see `DataTable` / `_style_tables`).
"""

from __future__ import annotations

import tkinter as tk
from decimal import Decimal, InvalidOperation
from tkinter import messagebox

import customtkinter as ctk

from ..config import settings
from .admin import AdminDashboard
from .client import ApiClient, ApiError
from .event_cards import EventCardList
from .event_details import EventDetailsView
from .review import ReviewDialog
from .widgets import COLORS, DataTable, _fmt_dt, _money, _style_tables

CATEGORIES = ["All", "Concert", "Conference", "Sports"]
ALL_VENUES = "All venues"
PAYMENT_METHODS = {"Card": "card", "PayPal": "paypal", "Apple Pay": "apple_pay"}
APPEARANCE_MODES = ["System", "Light", "Dark"]
MAX_QTY = 50
TRENDING_LIMIT = 10
ADMIN_LABEL = "ADMIN"  # top entry in the user menu
ADMIN_EMAIL = settings.admin_email  # its own account in `users` (02_seed.sql), used for /admin calls
ORDERS_TAB, ADMIN_TAB = "My Orders", "Admin Dashboard"  # the same tab, renamed by role
MAX_TICKET_ROWS = 3  # ticket table grows to this many rows, then scrolls (keeps the purchase area compact)


class TicketingApp(ctk.CTk):
    def __init__(self, client: ApiClient | None = None) -> None:
        ctk.set_appearance_mode("System")
        ctk.set_default_color_theme("blue")
        super().__init__()
        self.title("Event Ticketing")
        self.geometry("1240x840")
        self.minsize(1040, 760)

        self.api = client or ApiClient()
        self.users: dict[str, int] = {}  # option label -> user_id
        self.admin_user_id: int | None = None  # the user ADMIN acts as
        self.orders_tab_name = ORDERS_TAB
        self.ticket_types: dict[str, dict] = {}  # tree iid -> ticket type
        self.events: dict[str, dict] = {}  # tree iid -> event
        self.detail_doc: tuple[str, dict] | None = None  # (event iid, details document) on screen

        self.title_font = ctk.CTkFont(size=20, weight="bold")
        self.heading_font = ctk.CTkFont(size=16, weight="bold")
        self.small_font = ctk.CTkFont(size=12)

        _style_tables(self)
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)
        self._build_sidebar()
        self._build_main()

        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.after(100, self.refresh_all)

    # ---------- layout ----------

    def _build_sidebar(self) -> None:
        side = ctk.CTkFrame(self, width=230, corner_radius=0)
        side.grid(row=0, column=0, sticky="nsw")
        side.grid_propagate(False)
        side.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(side, text="🎟  Event Ticketing", font=self.title_font).grid(
            row=0, column=0, padx=20, pady=(24, 20), sticky="w"
        )

        ctk.CTkLabel(side, text="Signed in as", font=self.small_font, text_color=COLORS["muted"]).grid(
            row=1, column=0, padx=20, sticky="w"
        )
        self.user_menu = ctk.CTkOptionMenu(
            side, values=["—"], command=lambda _: self._on_user_changed(), dynamic_resizing=False
        )
        self.user_menu.grid(row=2, column=0, padx=20, pady=(4, 12), sticky="ew")

        ctk.CTkButton(side, text="⟳  Refresh", command=self.refresh_all).grid(
            row=3, column=0, padx=20, pady=4, sticky="ew"
        )

        side.grid_rowconfigure(4, weight=1)  # spacer

        ctk.CTkLabel(side, text="Data sources", font=self.small_font, text_color=COLORS["muted"]).grid(
            row=5, column=0, padx=20, pady=(0, 4), sticky="w"
        )
        self.status_labels: dict[str, ctk.CTkLabel] = {}
        for i, (key, label) in enumerate(
            [("api", "FastAPI"), ("postgres", "PostgreSQL (Supabase)"), ("mongo", "MongoDB"), ("redis", "Redis")]
        ):
            row = ctk.CTkFrame(side, fg_color="transparent")
            if key != "api":  # API status is still tracked, just not shown
                row.grid(row=6 + i, column=0, padx=20, sticky="ew")
            lbl = ctk.CTkLabel(row, text=f"●  {label}", anchor="w", text_color=COLORS["off"])
            lbl.pack(side="left")
            self.status_labels[key] = lbl
        # On/off switch for the API's Redis event cache, beside the Redis status.
        # Only caching is affected; trending view counts keep working.
        self.redis_switch = ctk.CTkSwitch(
            row, text="Off", width=60, switch_width=34, switch_height=16, command=self._toggle_redis_cache
        )
        self.redis_switch.pack(side="right")
        self.redis_switch.configure(state="disabled")
        self.repo_label = ctk.CTkLabel(side, text="", font=self.small_font, text_color=COLORS["muted"])
        self.repo_label.grid(row=10, column=0, padx=20, pady=(2, 14), sticky="w")

        ctk.CTkLabel(side, text="Appearance", font=self.small_font, text_color=COLORS["muted"]).grid(
            row=11, column=0, padx=20, sticky="w"
        )
        appearance = ctk.CTkSegmentedButton(side, values=APPEARANCE_MODES, command=self._set_appearance)
        appearance.set("System")
        appearance.grid(row=12, column=0, padx=20, pady=(4, 20), sticky="ew")

    def _build_main(self) -> None:
        self.tabs = ctk.CTkTabview(self, corner_radius=10, command=self._on_tab_changed)
        self.tabs.grid(row=0, column=1, sticky="nsew", padx=16, pady=(6, 16))
        self._build_events_tab(self.tabs.add("Browse Events"))
        self._build_trending_tab(self.tabs.add("Trending Events"))
        self._build_orders_tab(self.tabs.add(ORDERS_TAB))

    def _build_events_tab(self, tab: ctk.CTkFrame) -> None:
        tab.grid_columnconfigure(0, weight=1)
        tab.grid_rowconfigure(1, weight=1)

        filters = ctk.CTkFrame(tab, fg_color="transparent")
        filters.grid(row=0, column=0, sticky="ew", pady=(4, 10))
        self.category = ctk.CTkSegmentedButton(filters, values=CATEGORIES, command=lambda _: self.load_events())
        self.category.set("All")
        self.category.pack(side="left")
        # Venue filter: the API answers it with Q1 (events JOIN venues WHERE v.name = :venue).
        self.venue_menu = ctk.CTkOptionMenu(
            filters, values=[ALL_VENUES], width=200, dynamic_resizing=False, command=lambda _: self.load_events()
        )
        self.venue_menu.set(ALL_VENUES)
        self.venue_menu.pack(side="left", padx=(10, 0))

        self.events_list = EventCardList(
            tab, on_select=self._on_event_selected, on_reselect=self.show_event_details
        )
        self.events_list.grid(row=1, column=0, sticky="nsew")

        # --- side column: details (top 2/3) + purchase (bottom 1/3) ---
        panel = ctk.CTkFrame(tab, width=420, corner_radius=10)
        panel.grid(row=0, column=1, rowspan=2, sticky="nsew", padx=(14, 0), pady=(4, 0))
        panel.grid_propagate(False)
        panel.grid_columnconfigure(0, weight=1)
        # Purchase area takes only the height it needs; details get the rest.
        panel.grid_rowconfigure(0, weight=1)

        self.details_view = EventDetailsView(panel)
        self.details_view.grid(row=0, column=0, sticky="nsew", padx=4, pady=(4, 0))

        ctk.CTkFrame(panel, height=2, fg_color=COLORS["heading_bg"]).grid(row=1, column=0, sticky="ew", padx=12)

        buy = ctk.CTkFrame(panel, fg_color="transparent")
        buy.grid(row=2, column=0, sticky="ew", padx=12, pady=(8, 10))
        buy.grid_columnconfigure(0, weight=1)

        # ticket table: only as tall as its rows (see load_ticket_types)
        self.tt_table = DataTable(
            buy, {"type": 170, "price": 90, "left": 70}, anchors={"price": "e", "left": "e"}, compact=True
        )
        self.tt_table.grid(row=1, column=0, sticky="ew")
        self.tt_table.tree.bind("<<TreeviewSelect>>", lambda _: self._update_total())

        # quantity stepper + payment method on one row
        opts = ctk.CTkFrame(buy, fg_color="transparent")
        opts.grid(row=2, column=0, sticky="ew", pady=(8, 6))
        ctk.CTkLabel(opts, text="Qty").pack(side="left", padx=(2, 6))
        ctk.CTkButton(opts, text="−", width=28, height=28, command=lambda: self._step_qty(-1)).pack(side="left")
        self.qty_var = tk.StringVar(value="1")
        self.qty_var.trace_add("write", lambda *_: self._update_total())
        ctk.CTkEntry(opts, textvariable=self.qty_var, width=40, height=28, justify="center").pack(side="left", padx=4)
        ctk.CTkButton(opts, text="+", width=28, height=28, command=lambda: self._step_qty(1)).pack(side="left")
        self.method = ctk.CTkSegmentedButton(opts, values=list(PAYMENT_METHODS), height=28)
        self.method.set("Card")
        self.method.pack(side="right")

        # total + buy on one row
        checkout = ctk.CTkFrame(buy, fg_color="transparent")
        checkout.grid(row=3, column=0, sticky="ew")
        self.total_label = ctk.CTkLabel(checkout, text="Total: —", font=self.heading_font, anchor="w")
        self.total_label.pack(side="left", padx=(2, 0))
        self.buy_button = ctk.CTkButton(
            checkout, text="Buy Tickets", width=170, height=38, font=ctk.CTkFont(size=15, weight="bold"),
            command=self.buy,
        )
        self.buy_button.pack(side="right")

    def _build_trending_tab(self, tab: ctk.CTkFrame) -> None:
        tab.grid_columnconfigure(0, weight=1)
        tab.grid_rowconfigure(2, weight=1)
        head = ctk.CTkFrame(tab, fg_color="transparent")
        head.grid(row=0, column=0, sticky="ew", pady=(4, 2))
        ctk.CTkLabel(head, text=f"Top {TRENDING_LIMIT} most-viewed events", font=self.heading_font).pack(side="left")
        ctk.CTkButton(head, text="⟳", width=32, command=self.load_trending).pack(side="right")
        self.trending_note = ctk.CTkLabel(
            tab, text="", font=self.small_font, text_color=COLORS["muted"], anchor="w", justify="left"
        )
        self.trending_note.grid(row=1, column=0, sticky="ew", pady=(0, 8))
        self.trending_table = DataTable(
            tab,
            {"rank": 60, "event": 280, "category": 110, "date": 190, "venue": 200, "views": 90},
            anchors={"rank": "center", "views": "e"},
        )
        self.trending_table.grid(row=2, column=0, sticky="nsew")
        self.trending_table.tree.bind("<Double-1>", lambda _: self._open_trending_event())

    def _build_orders_tab(self, tab: ctk.CTkFrame) -> None:
        """Customers see their orders here; ADMIN sees the Admin Dashboard in the same tab."""
        tab.grid_columnconfigure(0, weight=1)
        tab.grid_rowconfigure(0, weight=1)
        self.admin_view = AdminDashboard(
            tab, self.api, admin_id=lambda: self.admin_user_id, on_events_changed=self._on_events_changed,
            heading_font=self.heading_font,
        )
        self.orders_view = ctk.CTkFrame(tab, fg_color="transparent")
        self.orders_view.grid(row=0, column=0, sticky="nsew")
        self.orders_view.grid_columnconfigure(0, weight=1)
        self.orders_view.grid_rowconfigure(1, weight=1)
        self.orders_summary = ctk.CTkLabel(self.orders_view, text="", font=self.heading_font, anchor="w")
        self.orders_summary.grid(row=0, column=0, sticky="ew", pady=(4, 10))
        self.orders_table = DataTable(
            self.orders_view,
            {"order": 70, "date": 190, "event": 250, "ticket": 130, "qty": 60, "unit_price": 100, "total": 100},
            anchors={"order": "center", "qty": "center", "unit_price": "e", "total": "e"},
        )
        self.orders_table.grid(row=1, column=0, sticky="nsew")

    # ---------- small helpers ----------

    def _set_appearance(self, mode: str) -> None:
        ctk.set_appearance_mode(mode)
        _style_tables(self)

    def _qty(self) -> int | None:
        try:
            q = int(self.qty_var.get())
        except ValueError:
            return None
        return q if 1 <= q <= MAX_QTY else None

    def _step_qty(self, delta: int) -> None:
        self.qty_var.set(str(max(1, min(MAX_QTY, (self._qty() or 1) + delta))))

    def _update_total(self) -> None:
        iid, qty = self.tt_table.selected(), self._qty()
        if iid in self.ticket_types and qty:
            try:
                total = Decimal(str(self.ticket_types[iid]["price"])) * qty
            except InvalidOperation:
                total = None
            self.total_label.configure(text=f"Total: {_money(total)}" if total is not None else "Total: —")
        else:
            self.total_label.configure(text="Total: —")

    def _set_status(self, key: str, state: str) -> None:
        color = {"ok": "ok", "configured": "ok", "error": "error"}.get(state, "off")
        self.status_labels[key].configure(text_color=COLORS[color])

    def _show_redis_switch(self, enabled: bool, available: bool) -> None:
        self.redis_switch.configure(state="normal" if available else "disabled", text="On" if enabled else "Off")
        if enabled:
            self.redis_switch.select()
        else:
            self.redis_switch.deselect()

    def _toggle_redis_cache(self) -> None:
        want = bool(self.redis_switch.get())
        result = self._call(self.api.set_cache, want)
        if result is None:  # API unreachable or refused: put the switch back
            self._show_redis_switch(not want, available=False)
            return
        self._show_redis_switch(result["enabled"], available=True)

    def _call(self, fn, *args):
        """Run an API call; on failure mark the API offline instead of crashing."""
        try:
            return fn(*args)
        except ApiError as e:
            self._set_status("api", "error")
            self.repo_label.configure(text=str(e)[:60])
            return None

    @property
    def current_user_id(self) -> int | None:
        return self.users.get(self.user_menu.get())

    @property
    def is_admin(self) -> bool:
        return self.user_menu.get() == ADMIN_LABEL

    def _apply_role(self) -> None:
        """Rename the orders tab and swap its content to match the selected user."""
        want = ADMIN_TAB if self.is_admin else ORDERS_TAB
        if self.orders_tab_name != want:
            self.tabs.rename(self.orders_tab_name, want)
            self.orders_tab_name = want
        if self.is_admin:
            self.orders_view.grid_remove()
            self.admin_view.grid(row=0, column=0, sticky="nsew")
            if self.tabs.get() == ADMIN_TAB:
                self.admin_view.show()
        else:
            self.admin_view.grid_remove()
            self.orders_view.grid()

    def _on_user_changed(self) -> None:
        self._apply_role()
        self._update_buy_button()
        self.load_orders()
        self._render_details()  # the review button depends on who's selected

    def _on_events_changed(self) -> None:
        """An admin created/edited/deleted an event: refresh the customer-facing views."""
        self.load_events()
        self.load_trending()

    # ---------- data loading ----------

    def refresh_all(self) -> None:
        health = self._call(self.api.health)
        if health is None:
            for key in ("postgres", "mongo", "redis"):
                self._set_status(key, "off")
            self._show_redis_switch(False, available=False)
            messagebox.showwarning(
                "API offline",
                "Could not reach the FastAPI backend.\n\nStart it with:  uv run 642-api\nthen click Refresh.",
            )
            return
        for key in ("api", "postgres", "mongo", "redis"):
            self._set_status(key, health[key])
        self.repo_label.configure(text=f"Repository: {health['repository']}")
        self._show_redis_switch(health["redis_cache"], available=health["redis"] == "ok")
        self.load_users()
        self.load_venues()
        self.load_events()
        self.load_orders()
        self.load_trending()

    def _on_tab_changed(self) -> None:
        if self.tabs.get() == "Trending Events":
            self.load_trending()
        elif self.tabs.get() == ADMIN_TAB:
            self.admin_view.show()

    def load_trending(self) -> None:
        """Top events from the Redis sorted set; `viewed` is the popularity score."""
        self.trending_table.clear()
        try:
            events = self.api.trending(TRENDING_LIMIT)
        except ApiError as e:
            self.trending_note.configure(text=f"Trending unavailable: {e}")
            return
        if not events:
            self.trending_note.configure(text="No views yet. Open some events in Browse Events.")
            return
        self.trending_note.configure(text="Popularity score = number of views.  Double-click an event to open it.")
        for rank, e in enumerate(events, start=1):
            self.trending_table.tree.insert(
                "",
                "end",
                iid=str(e["event_id"]),
                values=(f"#{rank}", e["title"], e["category"].title(), _fmt_dt(e["start_time"]), e["venue_name"],
                        f"{e['viewed']:,}"),
            )

    def _open_trending_event(self) -> None:
        iid = self.trending_table.selected()
        if iid is None:
            return
        self.tabs.set("Browse Events")
        if iid not in self.events:  # filtered out by the current category/venue
            self.category.set("All")
            self.venue_menu.set(ALL_VENUES)
            self.load_events()
        self.events_list.select(iid)

    def load_users(self) -> None:
        users = self._call(self.api.users) or []
        admin = next((u for u in users if u.get("email") == ADMIN_EMAIL and u.get("role") == "admin"), None)
        self.admin_user_id = admin["user_id"] if admin else None
        # ADMIN first (its own account), then every other user as an ordinary entry.
        self.users = {ADMIN_LABEL: self.admin_user_id} if admin else {}
        self.users |= {u["full_name"]: u["user_id"] for u in users if u is not admin}
        labels = list(self.users) or ["—"]
        self.user_menu.configure(values=labels)
        if self.user_menu.get() not in self.users:  # start as a customer, not ADMIN
            self.user_menu.set(next((l for l in labels if l != ADMIN_LABEL), labels[0]))
        self._apply_role()

    def load_venues(self) -> None:
        venues = self._call(self.api.venues) or []
        names = [ALL_VENUES] + [v["name"] for v in venues]
        self.venue_menu.configure(values=names)
        if self.venue_menu.get() not in names:
            self.venue_menu.set(ALL_VENUES)

    def load_events(self) -> None:
        cat, venue = self.category.get(), self.venue_menu.get()
        events = self._call(
            self.api.events, None if cat == "All" else cat.lower(), None if venue == ALL_VENUES else venue
        ) or []
        self.events_list.clear()
        self.events.clear()
        self._show_event(None)
        for e in events:
            iid = str(e["event_id"])
            self.events[iid] = e
            self.events_list.add(iid, e)
        self.events_list.show_empty()

    def _on_event_selected(self) -> None:
        self.load_ticket_types()
        if self.events_list.selected():
            self.show_event_details()

    def show_event_details(self) -> None:
        """Show the selected event's MongoDB document in the side column."""
        iid = self.events_list.selected()
        if iid is None:
            return
        event = self.events[iid]
        meta = f"{event['venue_name']}\n{_fmt_dt(event['start_time'])}"
        self.details_view.show_message(event["title"], "Loading details…", meta)
        self.details_view.update_idletasks()
        try:
            doc = self.api.event_details(int(iid))  # counts as a view (Redis trending set)
        except ApiError as e:
            self.detail_doc = None
            self.details_view.show_message(event["title"], f"Details unavailable.\n\n{e}", meta)
            return
        event["viewed"] = doc.get("viewed", 0)
        self.events_list.set_views(iid, event["viewed"])
        self.detail_doc = (iid, doc)
        self._render_details()

    def _render_details(self) -> None:
        """Draw the details document on screen, with a review button if the selected user may review.

        Re-drawing (after switching user or posting a review) doesn't refetch the
        details, so it doesn't count another view.
        """
        if self.detail_doc is None or self.detail_doc[0] != self.events_list.selected():
            return
        iid, doc = self.detail_doc
        event = self.events[iid]
        meta = f"{event['venue_name']}\n{_fmt_dt(event['start_time'])}"
        action, note = None, ""
        uid = self.current_user_id
        if uid is not None and not self.is_admin:  # ADMIN never gets a review button
            try:
                check = self.api.review_eligibility(int(iid), uid)
            except ApiError:
                check = None
            if check and check["can_review"]:
                label = "Edit your review" if check.get("existing") else "Write a review"
                action = (label, lambda: self._open_review(iid, check))
            elif check:
                note = check["reason"]
        self.details_view.show_document(doc, meta, review_action=action, review_note=note)

    def _open_review(self, iid: str, check: dict) -> None:
        def saved(doc: dict) -> None:
            if self.detail_doc and self.detail_doc[0] == iid:
                doc["viewed"] = self.detail_doc[1].get("viewed", 0)
                self.detail_doc = (iid, doc)
                self._render_details()

        ReviewDialog(
            self, self.api, self.events[iid], self.current_user_id, check["review_type"], check.get("existing"), saved
        )

    def _show_event(self, event: dict | None) -> None:
        self.tt_table.clear()
        self.tt_table.fit_rows(MAX_TICKET_ROWS)
        self.ticket_types.clear()
        if event is None:
            self.details_view.show_message("Select an event", "Pick an event on the left to see its details and tickets.")
            self.tt_table.grid_remove()  # no empty table header before an event is chosen
        else:
            self.tt_table.grid()
        self._update_total()

    def load_ticket_types(self) -> None:
        iid = self.events_list.selected()
        self._show_event(self.events.get(iid))
        if iid is None:
            return
        for t in self._call(self.api.ticket_types, int(iid)) or []:
            tid = str(t["ticket_type_id"])
            self.ticket_types[tid] = t
            left = t["quantity_total"] - t["quantity_sold"]
            self.tt_table.tree.insert("", "end", iid=tid, values=(t["name"], _money(t["price"]), left or "Sold out"))
        self.tt_table.fit_rows(MAX_TICKET_ROWS)
        # completed events can't be purchased
        self._update_buy_button()

    def _update_buy_button(self) -> None:
        # Completed events can't be bought, and ADMIN manages events rather than buying tickets.
        iid = self.events_list.selected()
        purchasable = iid in self.events and self.events[iid]["status"] == "scheduled" and not self.is_admin
        self.buy_button.configure(state="normal" if purchasable else "disabled")

    def load_orders(self) -> None:
        self.orders_table.clear()
        uid = self.current_user_id
        if uid is None or self.is_admin:
            self.orders_summary.configure(text="")
            return
        orders = self._call(self.api.orders, uid) or []
        spent = sum((Decimal(str(o["total_amount"])) for o in orders), Decimal("0"))
        self.orders_summary.configure(
            text=f"{len(orders)} order{'s' if len(orders) != 1 else ''}  ·  {_money(spent)} spent"
        )
        for o in orders:
            for item in o["items"]:
                self.orders_table.tree.insert(
                    "",
                    "end",
                    values=(
                        f"#{o['order_id']}",
                        _fmt_dt(o["order_date"]),
                        item["event_title"],
                        item["ticket_name"],
                        item["quantity"],
                        _money(item["unit_price"]),
                        _money(o["total_amount"]),
                    ),
                )

    # ---------- actions ----------

    def buy(self) -> None:
        uid, tid, qty = self.current_user_id, self.tt_table.selected(), self._qty()
        if uid is None:
            messagebox.showinfo("Buy tickets", "Select a user first.")
            return
        if self.is_admin:
            messagebox.showinfo("Buy tickets", "ADMIN can't buy tickets. Switch to a user account.")
            return
        if tid is None:
            messagebox.showinfo("Buy tickets", "Select an event and a ticket type first.")
            return
        if qty is None:
            messagebox.showerror("Buy tickets", f"Quantity must be a whole number from 1 to {MAX_QTY}.")
            return

        tt = self.ticket_types[tid]
        method_label = self.method.get()
        total = Decimal(str(tt["price"])) * qty
        if not messagebox.askyesno(
            "Confirm purchase", f"Buy {qty} × {tt['name']} for {_money(total)} via {method_label}?"
        ):
            return
        try:
            order = self.api.create_order(uid, tt["ticket_type_id"], qty, PAYMENT_METHODS[method_label])
        except ApiError as e:
            messagebox.showerror("Purchase failed", str(e))
            return
        messagebox.showinfo("Purchase complete", f"Order #{order['order_id']} paid — {_money(order['total_amount'])}")
        self.load_ticket_types()
        if tid in self.ticket_types:  # keep the ticket type selected after reload
            self.tt_table.tree.selection_set(tid)
        self.load_orders()

    def _on_close(self) -> None:
        self.api.close()
        self.destroy()


def run() -> None:
    TicketingApp().mainloop()
