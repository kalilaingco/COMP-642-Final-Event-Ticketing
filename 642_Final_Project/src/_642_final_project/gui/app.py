"""CustomTkinter front end. All data comes from the FastAPI backend via ApiClient.

CustomTkinter has no table widget, so tables are ttk.Treeviews restyled to
match the current CTk appearance mode (see `DataTable` / `_style_tables`).
"""

from __future__ import annotations

import tkinter as tk
from datetime import datetime
from decimal import Decimal, InvalidOperation
from tkinter import messagebox, ttk

import customtkinter as ctk
from customtkinter.windows.widgets.scaling import ScalingTracker

from .client import ApiClient, ApiError
from .event_cards import EventCardList
from .event_details import EventDetailsView

CATEGORIES = ["All", "Concert", "Conference", "Sports"]
PAYMENT_METHODS = {"Card": "card", "PayPal": "paypal", "Apple Pay": "apple_pay"}
APPEARANCE_MODES = ["System", "Light", "Dark"]
MAX_QTY = 50
MAX_TICKET_ROWS = 3  # ticket table grows to this many rows, then scrolls (keeps the purchase area compact)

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
        self.ticket_types: dict[str, dict] = {}  # tree iid -> ticket type
        self.events: dict[str, dict] = {}  # tree iid -> event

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
            side, values=["—"], command=lambda _: self.load_orders(), dynamic_resizing=False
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
            lbl = ctk.CTkLabel(side, text=f"●  {label}", anchor="w", text_color=COLORS["off"])
            lbl.grid(row=6 + i, column=0, padx=20, sticky="ew")
            self.status_labels[key] = lbl
        self.repo_label = ctk.CTkLabel(side, text="", font=self.small_font, text_color=COLORS["muted"])
        self.repo_label.grid(row=10, column=0, padx=20, pady=(2, 14), sticky="w")

        ctk.CTkLabel(side, text="Appearance", font=self.small_font, text_color=COLORS["muted"]).grid(
            row=11, column=0, padx=20, sticky="w"
        )
        appearance = ctk.CTkSegmentedButton(side, values=APPEARANCE_MODES, command=self._set_appearance)
        appearance.set("System")
        appearance.grid(row=12, column=0, padx=20, pady=(4, 20), sticky="ew")

    def _build_main(self) -> None:
        self.tabs = ctk.CTkTabview(self, corner_radius=10)
        self.tabs.grid(row=0, column=1, sticky="nsew", padx=16, pady=(6, 16))
        self._build_events_tab(self.tabs.add("Browse Events"))
        self._build_orders_tab(self.tabs.add("My Orders"))

    def _build_events_tab(self, tab: ctk.CTkFrame) -> None:
        tab.grid_columnconfigure(0, weight=1)
        tab.grid_rowconfigure(1, weight=1)

        self.category = ctk.CTkSegmentedButton(tab, values=CATEGORIES, command=lambda _: self.load_events())
        self.category.set("All")
        self.category.grid(row=0, column=0, sticky="w", pady=(4, 10))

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

    def _build_orders_tab(self, tab: ctk.CTkFrame) -> None:
        tab.grid_columnconfigure(0, weight=1)
        tab.grid_rowconfigure(1, weight=1)
        self.orders_summary = ctk.CTkLabel(tab, text="", font=self.heading_font, anchor="w")
        self.orders_summary.grid(row=0, column=0, sticky="ew", pady=(4, 10))
        self.orders_table = DataTable(
            tab,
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

    # ---------- data loading ----------

    def refresh_all(self) -> None:
        health = self._call(self.api.health)
        if health is None:
            for key in ("postgres", "mongo", "redis"):
                self._set_status(key, "off")
            messagebox.showwarning(
                "API offline",
                "Could not reach the FastAPI backend.\n\nStart it with:  uv run 642-api\nthen click Refresh.",
            )
            return
        for key in ("api", "postgres", "mongo", "redis"):
            self._set_status(key, health[key])
        self.repo_label.configure(text=f"Repository: {health['repository']}")
        self.load_users()
        self.load_events()
        self.load_orders()

    def load_users(self) -> None:
        users = self._call(self.api.users) or []
        self.users = {f"{u['full_name']}": u["user_id"] for u in users}
        labels = list(self.users) or ["—"]
        self.user_menu.configure(values=labels)
        if self.user_menu.get() not in self.users:
            self.user_menu.set(labels[0])

    def load_events(self) -> None:
        cat = self.category.get()
        events = self._call(self.api.events, None if cat == "All" else cat.lower()) or []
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
            self.details_view.show_document(self.api.event_details(int(iid)), meta)
        except ApiError as e:
            self.details_view.show_message(event["title"], f"Details unavailable.\n\n{e}", meta)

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
        purchasable = self.events[iid]["status"] == "scheduled"
        self.buy_button.configure(state="normal" if purchasable else "disabled")

    def load_orders(self) -> None:
        self.orders_table.clear()
        uid = self.current_user_id
        if uid is None:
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
