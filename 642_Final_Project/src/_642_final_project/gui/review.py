"""Dialog for writing (or editing) a review of an event the user has tickets for."""

from __future__ import annotations

from collections.abc import Callable
from tkinter import messagebox

import customtkinter as ctk

from .client import ApiClient, ApiError

STAR = ("#E0A800", "#F5C542")
STAR_OFF = ("gray70", "gray40")
MAX_COMMENT = 1000


class ReviewDialog(ctk.CTkToplevel):
    def __init__(
        self,
        master,
        api: ApiClient,
        event: dict,
        user_id: int,
        review_type: str,
        existing: dict | None,
        on_saved: Callable[[dict], None],
    ) -> None:
        super().__init__(master)
        self.api, self.event, self.user_id, self.on_saved = api, event, user_id, on_saved
        self.rating = int((existing or {}).get("rating") or 0)
        self.title("Edit your review" if existing else "Write a review")
        self.geometry("460x400")
        self.minsize(420, 360)
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(4, weight=1)

        ctk.CTkLabel(self, text=event["title"], font=ctk.CTkFont(size=18, weight="bold"), anchor="w").grid(
            row=0, column=0, sticky="ew", padx=20, pady=(16, 0)
        )
        kind = "Pre-event review (the event hasn't started yet)" if review_type == "pre-event" else "Post-event review"
        if existing:
            kind += " · replaces your earlier one"
        ctk.CTkLabel(self, text=kind, text_color=("gray40", "gray60"), anchor="w").grid(
            row=1, column=0, sticky="ew", padx=20
        )

        stars = ctk.CTkFrame(self, fg_color="transparent")
        stars.grid(row=2, column=0, sticky="w", padx=14, pady=(12, 4))
        self.star_buttons = []
        for value in range(1, 6):
            b = ctk.CTkButton(
                stars, text="★", width=40, height=40, fg_color="transparent", hover_color=("gray85", "gray25"),
                font=ctk.CTkFont(size=28), command=lambda v=value: self._set_rating(v),
            )
            b.pack(side="left")
            self.star_buttons.append(b)
        self.rating_label = ctk.CTkLabel(stars, text="", text_color=("gray40", "gray60"))
        self.rating_label.pack(side="left", padx=(8, 0))

        ctk.CTkLabel(self, text="Comment", anchor="w").grid(row=3, column=0, sticky="ew", padx=20, pady=(6, 2))
        self.comment = ctk.CTkTextbox(self, wrap="word")
        self.comment.grid(row=4, column=0, sticky="nsew", padx=20)
        if existing:
            self.comment.insert("1.0", existing.get("comment") or "")

        buttons = ctk.CTkFrame(self, fg_color="transparent")
        buttons.grid(row=5, column=0, sticky="e", padx=20, pady=14)
        ctk.CTkButton(buttons, text="Cancel", width=100, fg_color="gray50", hover_color="gray40",
                      command=self.destroy).pack(side="left", padx=(0, 8))
        ctk.CTkButton(buttons, text="Submit", width=120, command=self._submit).pack(side="left")

        self._set_rating(self.rating)
        self.transient(master.winfo_toplevel())
        self.after(150, self._make_modal)

    def _make_modal(self) -> None:
        if self.winfo_exists():
            self.grab_set()
            self.comment.focus_set()

    def _set_rating(self, value: int) -> None:
        self.rating = value
        for i, b in enumerate(self.star_buttons, start=1):
            b.configure(text_color=STAR if i <= value else STAR_OFF)
        self.rating_label.configure(text=f"{value} / 5" if value else "Pick a rating")

    def _submit(self) -> None:
        comment = self.comment.get("1.0", "end").strip()
        if not self.rating:
            messagebox.showerror("Review", "Pick a rating from 1 to 5 stars.", parent=self)
            return
        if not comment:
            messagebox.showerror("Review", "Write a short comment.", parent=self)
            return
        if len(comment) > MAX_COMMENT:
            messagebox.showerror("Review", f"Keep the comment under {MAX_COMMENT} characters.", parent=self)
            return
        try:
            doc = self.api.add_review(self.event["event_id"], self.user_id, self.rating, comment)
        except ApiError as e:
            messagebox.showerror("Review not saved", str(e), parent=self)
            return
        self.grab_release()
        self.destroy()
        self.on_saved(doc)
