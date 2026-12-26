# SPDX-License-Identifier: MPL-2.0
"""Offline DEUS shell. Only two historical pages and their local input logic."""
from __future__ import annotations

import time
import tkinter as tk
from typing import Any, Callable

from deus_visual_system import PALETTE, SPACING, TYPOGRAPHY, state_color, tk_font
from offline_session import OfflineSession


COLORS = {
    "window": PALETTE["window"], "sidebar": PALETTE["sidebar"],
    "panel": PALETTE["surface"], "panel_alt": PALETTE["surface_raised"],
    "border": PALETTE["border"], "text": PALETTE["text"],
    "muted": PALETTE["text_secondary"], "accent": PALETTE["accent"],
    "accent_dark": PALETTE["accent_deep"], "good": PALETTE["success"],
    "warning": PALETTE["warning"], "danger": PALETTE["error"],
}

class SectionCard:
    def __init__(self, parent: Any, title: str, subtitle: str = "") -> None:
        import tkinter as tk

        self.frame = tk.Frame(
            parent,
            bg=COLORS["panel"],
            highlightbackground=COLORS["border"],
            highlightthickness=1,
            padx=SPACING.card_padding,
            pady=SPACING.md,
        )
        accent = tk.Frame(self.frame, bg=PALETTE["accent_deep"], height=3)
        accent.pack(fill="x", pady=(0, SPACING.md))
        tk.Label(
            self.frame,
            text=title,
            bg=COLORS["panel"],
            fg=COLORS["text"],
            font=tk_font(TYPOGRAPHY.section, weight="bold"),
            anchor="w",
        ).pack(fill="x")
        if subtitle:
            tk.Label(
                self.frame,
                text=subtitle,
                bg=COLORS["panel"],
                fg=COLORS["muted"],
                font=tk_font(TYPOGRAPHY.label),
                anchor="w",
                justify="left",
                wraplength=720,
            ).pack(fill="x", pady=(4, 12))


class ProductShellPresenter:
    def __init__(self):
        self.shell = OfflineSession()

    def set_resource_ceiling(self, value: str | float | None) -> str:
        if value in (None, "", "SYSTEM_DEFAULT"):
            parsed = None
        else:
            try:
                parsed = float(value)
            except (TypeError, ValueError):
                return "resource_ceiling_numeric_required"
        return self.shell.set_user_resource_ceiling(parsed).reason_code

    def update_partial(self, value: str) -> str:
        return self.shell.update_interaction_partial(value)

    def commit_interaction(self, value: str) -> str:
        return self.shell.commit_interaction_text(value)

    def cancel_interaction(self) -> str:
        return self.shell.cancel_interaction()


class ProductShellViewModel:
    navigation_pages = ("Interaction", "Performance")
    status = "Isolated demo"
    mode = "Offline"
    operating_mode = "Observe only"

    def __init__(self, presenter):
        self.experience = presenter.shell.experience


class TkProductShellApp:
    def __init__(self, root):
        self._tk = tk
        self.root = root
        self.root.title("DEUS  |  Historical shell in isolation")
        self.root.configure(bg=COLORS["window"])
        self.presenter = ProductShellPresenter()
        self._current_page = "Interaction"
        self._page_title = tk.StringVar()
        self._header_state = tk.StringVar()
        self._header_mode = tk.StringVar()
        self._message = tk.StringVar(value="Offline demo / In-memory state only")
        self._navigation_signature = ()
        self._nav_buttons = {}
        self._validation_controls = {}
        self._interaction_partial_update_count = 0
        self._interaction_partial_update_latencies_ms = []
        self._build_shell()
        tk.Label(self._role_area, text="ISOLATED DEMO", bg=COLORS["sidebar"],
                 fg=PALETTE["accent"], font=("Segoe UI Semibold", 10)).pack(anchor="w")
        tk.Label(self._role_area, text="Two original views\nIn-memory session only",
                 bg=COLORS["sidebar"], fg=COLORS["muted"],
                 justify="left", font=("Segoe UI", 9)).pack(anchor="w", pady=6)
        self._show_page(self._current_page)

    def _show_page(self, page):
        for child in self._content.winfo_children():
            child.destroy()
        self._current_page = page
        self._page_updaters = []
        self._validation_controls = {}
        self._message.set("Offline demo / In-memory state only")
        self._render()
        view = ProductShellViewModel(self.presenter)
        if page == "Performance":
            self._render_performance(view)
        else:
            self._render_interaction(view)

    def _render(self):
        view = ProductShellViewModel(self.presenter)
        self._update_chrome(view)
        for update in self._page_updaters:
            update(view)

    def _schedule_validation_publish(self):
        # Local UI refresh in place of historical diagnostics.
        self._render()

    # Historical shell, excluding wheel hook and privileged navigation.
    def _build_shell(self) -> None:
        tk = self._tk
        sidebar = tk.Frame(self.root, bg=COLORS["sidebar"], width=248)
        sidebar.pack(side="left", fill="y")
        sidebar.pack_propagate(False)
        brand = tk.Frame(sidebar, bg=COLORS["sidebar"])
        brand.pack(fill="x", padx=SPACING.lg, pady=(SPACING.lg, SPACING.xl))
        brand_row = tk.Frame(brand, bg=COLORS["sidebar"])
        brand_row.pack(fill="x")
        brand_eye = tk.Canvas(brand_row, width=38, height=28, bg=COLORS["sidebar"], highlightthickness=0)
        brand_eye.create_oval(2, 5, 36, 24, fill=PALETTE["accent_deep"], outline=PALETTE["accent"], width=2)
        brand_eye.create_oval(13, 7, 25, 22, fill=PALETTE["accent_bright"], outline="")
        brand_eye.create_oval(17, 11, 23, 18, fill=PALETTE["window"], outline="")
        brand_eye.pack(side="left", padx=(0, SPACING.sm))
        tk.Label(
            brand_row,
            text="DEUS",
            bg=COLORS["sidebar"],
            fg=COLORS["text"],
            font=tk_font(18, weight="bold"),
        ).pack(side="left", anchor="w")
        tk.Label(
            brand,
            text="Present · Bounded · Truthful",
            bg=COLORS["sidebar"],
            fg=COLORS["muted"],
            font=tk_font(TYPOGRAPHY.caption),
        ).pack(anchor="w", pady=(SPACING.xs, 0))
        self._nav = tk.Frame(sidebar, bg=COLORS["sidebar"])
        self._nav.pack(fill="both", expand=True, padx=10)
        self._role_area = tk.Frame(sidebar, bg=COLORS["sidebar"])
        self._role_area.pack(fill="x", padx=14, pady=14)

        main = tk.Frame(self.root, bg=COLORS["window"])
        main.pack(side="left", fill="both", expand=True)
        header = tk.Frame(main, bg=COLORS["window"], height=90)
        header.pack(fill="x", padx=28, pady=(18, 8))
        header.pack_propagate(False)
        self._eye = tk.Canvas(
            header, width=66, height=52, bg=COLORS["window"], highlightthickness=0
        )
        self._eye.pack(side="left", padx=(0, 14))
        header_text = tk.Frame(header, bg=COLORS["window"])
        header_text.pack(side="left", fill="both", expand=True)
        tk.Label(
            header_text,
            textvariable=self._page_title,
            bg=COLORS["window"],
            fg=COLORS["text"],
            font=("Segoe UI Semibold", 20),
        ).pack(anchor="w")
        tk.Label(
            header_text,
            textvariable=self._header_state,
            bg=COLORS["window"],
            fg=COLORS["muted"],
            font=("Segoe UI", 9),
        ).pack(anchor="w")
        tk.Label(
            header,
            textvariable=self._header_mode,
            bg=COLORS["panel_alt"],
            fg=COLORS["text"],
            font=("Segoe UI Semibold", 9),
            padx=12,
            pady=7,
        ).pack(side="right", anchor="n", pady=4)

        self._content = tk.Frame(main, bg=COLORS["window"])
        self._content.pack(fill="both", expand=True, padx=28, pady=(0, 8))
        self._transition_canvas = tk.Canvas(main, height=2, bg=COLORS["window"], highlightthickness=0)
        self._transition_canvas.place(x=0, y=0, relwidth=1)
        footer = tk.Frame(main, bg=COLORS["sidebar"], height=34)
        footer.pack(fill="x")
        footer.pack_propagate(False)
        tk.Label(
            footer,
            textvariable=self._message,
            bg=COLORS["sidebar"],
            fg=COLORS["muted"],
            font=("Segoe UI", 8),
        ).pack(side="left", padx=16, pady=8)

    def _rebuild_navigation(self, view: ProductShellViewModel) -> None:
        for child in self._nav.winfo_children():
            child.destroy()
        self._nav_buttons.clear()
        for page in view.navigation_pages:
            button = self._tk.Button(
                self._nav,
                text=page,
                command=lambda value=page: self._show_page(value),
                bg=COLORS["sidebar"],
                activebackground=COLORS["panel_alt"],
                fg=COLORS["text"],
                activeforeground=COLORS["text"],
                relief="flat",
                bd=0,
                padx=14,
                pady=10,
                anchor="w",
                font=("Segoe UI", 10),
                cursor="hand2",
            )
            button.pack(fill="x", pady=2)
            self._nav_buttons[page] = button
            self._validation_controls["nav:" + page] = button

    def _update_chrome(self, view: ProductShellViewModel) -> None:
        signature = tuple(view.navigation_pages)
        if signature != self._navigation_signature:
            self._rebuild_navigation(view)
            self._navigation_signature = signature
        self._page_title.set(self._current_page)
        experience = view.experience
        eye_state = str(experience["eye_state"])
        self._header_state.set(
            f"{eye_state.replace('_', ' ').title()}  •  {view.status}  •  Models not selected (Stage 11)"
        )
        self._header_mode.set(
            f"{view.mode.replace('_MODE', '').replace('_', ' ').title()}  ·  {view.operating_mode.replace('_', ' ').title()}"
        )
        self._draw_eye(eye_state)
        for name, button in self._nav_buttons.items():
            button.configure(
                bg=COLORS["panel_alt"] if name == self._current_page else COLORS["sidebar"],
                fg=COLORS["text"],
            )

    def _draw_eye(self, state: str) -> None:
        self._eye.delete("all")
        color = state_color(state)
        self._eye.create_polygon(4, 28, 12, 13, 31, 7, 54, 12, 63, 27, 54, 43, 33, 48, 13, 43, smooth=True, splinesteps=24, fill=PALETTE["surface_raised"], outline=color, width=2)
        self._eye.create_oval(21, 13, 46, 42, fill=color, outline="")
        self._eye.create_oval(28, 20, 39, 34, fill=PALETTE["window"], outline="")
        self._eye.create_oval(24, 16, 30, 23, fill=PALETTE["accent_bright"], outline="")

    def _dynamic_label(
        self,
        parent: Any,
        view: ProductShellViewModel,
        getter: Callable[[ProductShellViewModel], str],
        **kwargs: Any,
    ) -> Any:
        variable = self._tk.StringVar(value=str(getter(view)))
        label = self._tk.Label(parent, textvariable=variable, **kwargs)
        self._page_updaters.append(lambda current, var=variable, fn=getter: var.set(str(fn(current))))
        return label

    def _kv_dynamic(
        self,
        parent: Any,
        label: str,
        view: ProductShellViewModel,
        getter: Callable[[ProductShellViewModel], str],
        color: str | None = None,
    ) -> None:
        row = self._tk.Frame(parent, bg=COLORS["panel"])
        row.pack(fill="x", pady=3)
        self._tk.Label(row, text=label, bg=COLORS["panel"], fg=COLORS["muted"], font=("Segoe UI", 9)).pack(side="left")
        self._dynamic_label(
            row, view, getter, bg=COLORS["panel"], fg=color or COLORS["text"],
            font=("Segoe UI Semibold", 9),
        ).pack(side="right")

    def _card(self, parent: Any, title: str, subtitle: str = "") -> SectionCard:
        card = SectionCard(parent, title, subtitle)
        card.frame.pack(fill="x", pady=(0, 12))
        return card

    def _action_button(self, parent: Any, text: str, command: Callable[[], None], *, secondary: bool = False, danger: bool = False) -> Any:
        background = COLORS["danger"] if danger else COLORS["panel_alt"] if secondary else COLORS["accent_dark"]
        return self._tk.Button(
            parent,
            text=text,
            command=command,
            bg=background,
            fg="#FFFFFF",
            activebackground=COLORS["accent"] if not danger else "#D94D5E",
            activeforeground="#FFFFFF",
            disabledforeground="#6E7891",
            relief="flat",
            bd=0,
            padx=12,
            pady=8,
            cursor="hand2",
            font=("Segoe UI Semibold", 9),
        )

    def _render_interaction(self, view: ProductShellViewModel) -> None:
        interaction = view.experience["interaction"]
        card = self._card(
            self._content,
            "Streaming interaction shell",
            "Text changes are displayed as unstable until submitted. No model or live streaming STT is connected, and unstable text can never commit an external effect here.",
        )
        status = self._tk.Frame(card.frame, bg=COLORS["panel_alt"], padx=12, pady=10)
        status.pack(fill="x", pady=(0, 14))
        self._dynamic_label(status, view, lambda current: current.experience["interaction"]["phase"], bg=COLORS["panel_alt"], fg=COLORS["warning"], font=("Segoe UI Semibold", 9)).pack(side="left")
        self._dynamic_label(status, view, lambda current: current.experience["interaction"]["connection_state"], bg=COLORS["panel_alt"], fg=COLORS["muted"], font=("Segoe UI", 8)).pack(side="right")
        value = self._tk.StringVar(value=interaction["unstable_text"] or interaction["stable_text"])
        entry = self._tk.Entry(
            card.frame,
            textvariable=value,
            bg="#0E1527",
            fg=COLORS["text"],
            insertbackground=COLORS["text"],
            relief="flat",
            font=("Segoe UI", 11),
        )
        entry.pack(fill="x", ipady=10)
        self._validation_controls["interaction:entry"] = entry
        value.trace_add("write", lambda *_: self._interaction_partial_changed(value.get()))
        actions = self._tk.Frame(card.frame, bg=COLORS["panel"])
        actions.pack(fill="x", pady=(12, 0))
        self._action_button(actions, "Submit stable text", lambda: self._interaction_submit(value.get())).pack(side="left", padx=(0, 8))
        self._action_button(actions, "Cancel", self._interaction_cancel, secondary=True).pack(side="left")
        transcript = self._card(self._content, "Current presentation state")
        self._kv_dynamic(transcript.frame, "Unstable / partial", view, lambda current: current.experience["interaction"]["unstable_text"] or "—")
        self._kv_dynamic(transcript.frame, "Stable", view, lambda current: current.experience["interaction"]["stable_text"] or "—")
        self._dynamic_label(
            transcript.frame,
            view,
            lambda current: current.experience["interaction"]["output_text"] or "Waiting for text input.",
            bg=COLORS["panel"],
            fg=COLORS["muted"],
            font=("Segoe UI", 9),
            wraplength=720,
            justify="left",
        ).pack(fill="x", anchor="w", pady=(10, 0))

    def _interaction_partial_changed(self, value: str) -> None:
        started = time.perf_counter()
        self.presenter.update_partial(value)
        self._interaction_partial_update_count += 1
        self._interaction_partial_update_latencies_ms.append(
            (time.perf_counter() - started) * 1000.0
        )
        self._interaction_partial_update_latencies_ms = (
            self._interaction_partial_update_latencies_ms[-128:]
        )
        self._schedule_validation_publish()

    def _interaction_submit(self, value: str) -> None:
        self._message.set(self.presenter.commit_interaction(value))
        self._render()

    def _interaction_cancel(self) -> None:
        self._message.set(self.presenter.cancel_interaction())
        self._render()

    def _render_performance(self, view: ProductShellViewModel) -> None:
        resource = view.experience["resource_ceiling"]
        card = self._card(
            self._content,
            "Leave computing headroom",
            "This optional overall workload admission ceiling can only make LocalAgent more conservative. It cannot raise or replace hard system safety.",
        )
        self._kv_dynamic(card.frame, "Configured limit", view, lambda current: "System default" if current.experience["resource_ceiling"]["configured_limit_percent"] is None else f'{current.experience["resource_ceiling"]["configured_limit_percent"]:.0f}%')
        self._kv_dynamic(card.frame, "Current effective limit", view, lambda current: f'{current.experience["resource_ceiling"]["effective_limit_percent"]:.0f}%')
        self._kv_dynamic(card.frame, "Hard protection authority", view, lambda current: f'{current.experience["resource_ceiling"]["system_protection_percent"]:.0f}%', COLORS["warning"])
        self._kv_dynamic(card.frame, "Hard abort authority", view, lambda current: f'{current.experience["resource_ceiling"]["system_abort_percent"]:.0f}% (never a target)', COLORS["danger"])
        value = self._tk.StringVar(value="" if resource["configured_limit_percent"] is None else str(int(resource["configured_limit_percent"])))
        entry_row = self._tk.Frame(card.frame, bg=COLORS["panel"])
        entry_row.pack(fill="x", pady=(14, 0))
        entry = self._tk.Entry(entry_row, textvariable=value, width=10, bg="#0E1527", fg=COLORS["text"], insertbackground=COLORS["text"], relief="flat")
        entry.pack(side="left", ipady=7)
        self._validation_controls["resource_ceiling_entry"] = entry
        def update_resource_entry(current: ProductShellViewModel, var: Any = value, widget: Any = entry) -> None:
            if self.root.focus_get() is widget:
                return
            configured_value = current.experience["resource_ceiling"]["configured_limit_percent"]
            expected = "" if configured_value is None else str(int(configured_value))
            if var.get() != expected:
                var.set(expected)
        self._page_updaters.append(update_resource_entry)
        self._tk.Label(entry_row, text="% (10–65)", bg=COLORS["panel"], fg=COLORS["muted"]).pack(side="left", padx=8)
        apply_button = self._action_button(entry_row, "Apply", lambda: self._resource(value.get()))
        apply_button.pack(side="left", padx=6)
        default_button = self._action_button(entry_row, "Use system default", lambda: self._resource(None), secondary=True)
        default_button.pack(side="left")
        self._validation_controls["resource_ceiling_apply"] = apply_button
        self._validation_controls["resource_ceiling_default"] = default_button
        coverage = self._card(self._content, "Enforcement coverage")
        self._dynamic_label(coverage.frame, view, lambda current: current.experience["resource_ceiling"]["enforcement_coverage"], bg=COLORS["panel"], fg=COLORS["warning"], font=("Segoe UI", 9), wraplength=720, justify="left").pack(fill="x", anchor="w")
        self._tk.Label(coverage.frame, text="Commercial view intentionally omits per-process and per-agent diagnostics. Personal Admin can open the deeper resource dashboard.", bg=COLORS["panel"], fg=COLORS["muted"], font=("Segoe UI", 8), wraplength=720, justify="left").pack(fill="x", anchor="w", pady=(7, 0))

    def _resource(self, value: str | None) -> None:
        self._message.set(self.presenter.set_resource_ceiling(value))
        self._render()


if __name__ == "__main__":
    root = tk.Tk()
    root.geometry("1150x720")
    root.minsize(920, 640)
    app = TkProductShellApp(root)
    root.mainloop()
