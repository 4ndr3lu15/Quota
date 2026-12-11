"""Quota's window: Usage (plans, OpenRouter vs Google Cloud credits, spending targets),
Dashboard (graphs, targets, model & source breakdown), and Logs (model calls). GTK.

The data comes from the GTK-free modules: accounts (which accounts), usage (fetch and shape),
status (the one state), logs (MINITRON & Harness records), spend (ledger, targets, chart series).
Fetching runs in worker threads; the window only renders what they hand back, so it never blocks.
"""
from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gio, GLib, GObject, Gtk, Pango  # noqa: E402

from . import accounts, charts, codex, logs, settings, spend, status, usage  # noqa: E402
from .survey import account_jobs, fetch, find_accounts  # noqa: E402,F401  (screenshot.py replaces window.find_accounts)

REFRESH_SECONDS = 300
LOG_DAYS = 30
SPEND_DAYS = 14
TURNS_PER_GROUP = 50
MARK_ICON = "quota-monolito-symbolic"


def mark_class(state: str) -> str:
    """The top bar's two colors: green while you can work, red when out; dim while unknown."""
    return {"out": "out", "unknown": ""}.get(state, "good")


def window_caption(w: dict, now: float) -> str:
    parts = [w.get("detail"), status.relative_reset(w.get("resets_at"), now)]
    if w.get("utilization") is not None and w.get("total_seconds"):
        parts.append(status.projection_note(w["utilization"], w.get("resets_at"), w["total_seconds"], now))
    text = " · ".join(p for p in parts if p)
    return text[:1].upper() + text[1:]


def _clear(box: Gtk.Box):
    while (child := box.get_first_child()) is not None:
        box.remove(child)


def _label(text: str, *classes, xalign: float = 0.0) -> Gtk.Label:
    lbl = Gtk.Label(label=text, valign=Gtk.Align.CENTER, css_classes=list(classes))
    lbl.set_xalign(xalign)
    return lbl


def _row(title: str, subtitle: str = "", suffix: Gtk.Widget | None = None, lines: int = 0) -> Adw.ActionRow:
    row = Adw.ActionRow(title=title, subtitle=subtitle, use_markup=False, title_lines=lines, subtitle_lines=lines)
    if suffix is not None:
        row.add_suffix(suffix)
    return row


def _scrolled(child: Gtk.Widget, max_size: int = 760) -> Gtk.ScrolledWindow:
    clamp = Adw.Clamp(maximum_size=max_size, tightening_threshold=560, child=child)
    return Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, child=clamp, vexpand=True)


def _page_box() -> Gtk.Box:
    return Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=24, margin_top=24, margin_bottom=36,
                   margin_start=12, margin_end=12)


def _source_legend(sources: tuple[spend.SpendSource, ...], totals: dict[str, float] | None = None) -> Gtk.Widget:
    if hasattr(Adw, "WrapBox"):
        box = Adw.WrapBox(child_spacing=12, line_spacing=4)
    else:
        box = Gtk.Box(spacing=12, halign=Gtk.Align.START)
    for src in sources:
        item = Gtk.Box(spacing=6, valign=Gtk.Align.CENTER)
        item.append(charts.color_dot(src.color_key, size=9))
        text = src.label
        if totals is not None:
            text = f"{src.label} ({spend.fmt_usd(totals.get(src.id, 0.0))})"
        item.append(_label(text, "caption", "dim-label", "quota-cost"))
        box.append(item)
    return box


class Window(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="Quota", default_width=780, default_height=860,
                         width_request=360, height_request=294)
        self.settings = settings.load()
        self.claude: list[dict] = []
        self.agy: list[dict] = []
        self.codex: list[dict] = []
        self.router: list[dict] = []
        self.results: dict[str, tuple | None] = {}
        self.days: list[dict] = []
        self.harness_runs: list[dict] = []
        self.history: dict[str, dict[str, float]] = spend.load_history()
        self.days_loaded = False
        self.updated_at: float | None = None
        self.busy = False
        self._generation = 0

        self._toasts = Adw.ToastOverlay()
        view = Adw.ToolbarView()
        header = Adw.HeaderBar()
        self._refresh_button = Gtk.Button(icon_name="view-refresh-symbolic", tooltip_text="Refresh",
                                          action_name="win.refresh")
        header.pack_start(self._refresh_button)
        header.pack_end(Gtk.MenuButton(icon_name="open-menu-symbolic", tooltip_text="Main menu",
                                       menu_model=app.main_menu(), primary=True))

        self.stack = Adw.ViewStack(vexpand=True)
        self._usage_box = _page_box()
        self.stack.add_titled_with_icon(_scrolled(self._usage_box), "usage", "Usage", "power-profile-balanced-symbolic")

        self._dashboard_box = _page_box()
        self.stack.add_titled_with_icon(_scrolled(self._dashboard_box, max_size=820), "dashboard", "Dashboard",
                                        "utilities-system-monitor-symbolic")

        self._logs_box = _page_box()
        self._logs_stack = Gtk.Stack()
        self._logs_stack.add_named(_scrolled(self._logs_box), "list")
        self._logs_stack.add_named(Adw.StatusPage(icon_name="document-open-recent-symbolic", title="No model calls yet",
                                                  description="MINITRON's model calls appear here, by day, "
                                                              "with what each one cost"), "empty")
        self._logs_stack.add_named(Adw.Spinner(halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER,
                                               width_request=32, height_request=32), "loading")
        self._logs_stack.set_visible_child_name("loading")
        self.stack.add_titled_with_icon(self._logs_stack, "logs", "Logs", "view-list-symbolic")

        switcher = Adw.ViewSwitcher(stack=self.stack, policy=Adw.ViewSwitcherPolicy.WIDE)
        header.set_title_widget(switcher)
        bar = Adw.ViewSwitcherBar(stack=self.stack)
        view.add_top_bar(header)
        view.add_bottom_bar(bar)
        view.set_content(self.stack)
        self._toasts.set_child(view)
        self.set_content(self._toasts)

        narrow = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("max-width: 550sp"))
        narrow.add_setter(header, "title-widget", GObject.Value(Gtk.Widget, None))
        narrow.add_setter(bar, "reveal", True)
        self.add_breakpoint(narrow)

        for name, callback in (
            ("refresh", self.refresh),
            ("show-usage", lambda: self.show("usage")),
            ("show-dashboard", lambda: self.show("dashboard")),
            ("show-logs", lambda: self.show("logs")),
            ("edit-targets", self.open_targets_dialog),
        ):
            action = Gio.SimpleAction(name=name)
            action.connect("activate", lambda _a, _p, cb=callback: cb())
            self.add_action(action)

        initial_page = self.settings.get("page")
        self.stack.set_visible_child_name(initial_page if initial_page in ("usage", "dashboard", "logs") else "usage")
        self.stack.connect("notify::visible-child-name", self._on_page)

        self._watch_logs()
        self.render_usage()
        self.render_dashboard()
        self.refresh()
        self._timers = [GLib.timeout_add_seconds(REFRESH_SECONDS, self._auto_refresh),
                        GLib.timeout_add_seconds(60, self._tick)]
        self.connect("close-request", self._on_close)

    # ---- actions ----

    def show(self, page: str):
        self.stack.set_visible_child_name(page)

    def toast(self, text: str):
        self._toasts.add_toast(Adw.Toast(title=text))

    def _on_page(self, stack, _pspec):
        self.settings["page"] = stack.get_visible_child_name()
        settings.save(self.settings)

    def _on_close(self, *_):
        for source in self._timers:
            GLib.source_remove(source)
        self._timers = []
        if self._monitor:
            self._monitor.cancel()
        return False

    def _auto_refresh(self):
        self.refresh()
        return GLib.SOURCE_CONTINUE

    def _tick(self):
        """The reset times and paces move with the clock."""
        self.render_usage()
        self.render_dashboard()
        return GLib.SOURCE_CONTINUE

    def _open_uri(self, uri: str):
        Gtk.UriLauncher(uri=uri).launch(self, None, None)

    def _set_range(self, range_key: str):
        if self.settings.get("range") == range_key:
            return
        self.settings["range"] = range_key
        settings.save(self.settings)
        self.render_dashboard()

    def open_targets_dialog(self):
        """Adw.PreferencesDialog for daily, weekly, monthly, and yearly spending targets."""
        dialog = Adw.PreferencesDialog(title="Spending targets")
        page = Adw.PreferencesPage()

        scope_group = Adw.PreferencesGroup(
            title="Target scope",
            description="Choose which API spend counts toward your spending targets",
        )
        scope_keys = list(settings.TARGET_SCOPES)
        scope_names = [spend.SCOPE_LABELS[k] for k in scope_keys]
        scope_row = Adw.ComboRow(title="Track targets against", model=Gtk.StringList.new(scope_names))
        current_scope = self.settings.get("target_scope", "all")
        scope_row.set_selected(scope_keys.index(current_scope) if current_scope in scope_keys else 0)

        def on_scope_changed(row, _pspec):
            idx = row.get_selected()
            if 0 <= idx < len(scope_keys):
                self.settings["target_scope"] = scope_keys[idx]
                settings.save(self.settings)
                self.render_usage()
                self.render_dashboard()

        scope_row.connect("notify::selected", on_scope_changed)
        scope_group.add(scope_row)
        page.add(scope_group)

        targets_group = Adw.PreferencesGroup(
            title="Targets (USD)",
            description="Soft personal goals — set any period to $0 to hide its bar. "
                        "Nothing blocks your requests.",
        )
        targets = dict(self.settings.get("targets") or settings.DEFAULT_TARGETS)
        bounds = {
            "daily": (0.0, 500.0, 1.0),
            "weekly": (0.0, 2500.0, 5.0),
            "monthly": (0.0, 10000.0, 10.0),
            "yearly": (0.0, 100000.0, 50.0),
        }
        for period in settings.TARGET_PERIODS:
            lo, hi, step = bounds[period]
            adj = Gtk.Adjustment(value=float(targets.get(period, 0.0)), lower=lo, upper=hi,
                                 step_increment=step, page_increment=step * 5)
            row = Adw.SpinRow(
                title=f"{spend.PERIOD_LABELS[period]} target",
                subtitle="USD per " + {"daily": "day", "weekly": "week", "monthly": "month", "yearly": "year"}[period],
                adjustment=adj,
                digits=2,
            )

            def on_value(spin_row, _pspec, p=period):
                cur = dict(self.settings.get("targets") or settings.DEFAULT_TARGETS)
                cur[p] = round(float(spin_row.get_value()), 2)
                self.settings["targets"] = cur
                settings.save(self.settings)
                self.render_usage()
                self.render_dashboard()

            row.connect("notify::value", on_value)
            targets_group.add(row)

        page.add(targets_group)
        dialog.add(page)
        dialog.present(self)

    # ---- loading ----

    def refresh(self):
        if self.busy:
            return
        self.busy = True
        self._generation += 1
        generation = self._generation
        self._refresh_button.set_sensitive(False)
        threading.Thread(target=self._work, args=(generation,), daemon=True).start()

    def _work(self, generation):
        try:
            claude, router, agy, codex_accounts = find_accounts()
        except Exception:  # noqa: BLE001  no settings, no keyring: show what is on disk
            claude, router, agy, codex_accounts = accounts.claude_accounts(), [], accounts.agy_accounts(), codex.accounts()
        GLib.idle_add(self._got_accounts, generation, claude, router, agy, codex_accounts)
        jobs = account_jobs(claude, router, agy, codex_accounts)
        or_snapshots = []
        with ThreadPoolExecutor(max_workers=4) as pool:
            futures = {pool.submit(fetch, kind, a): (kind, a) for kind, a in jobs}
            for future, (kind, a) in futures.items():
                res = future.result()
                if kind == "openrouter" and res[0] == "ok":
                    or_snapshots.append(res[1])
                GLib.idle_add(self._got_result, generation, f"{kind}:{a['id']}", res)
        history = spend.record_snapshot(or_snapshots) if or_snapshots else spend.load_history()
        GLib.idle_add(self._got_history, generation, history)
        self._load_logs(generation)
        GLib.idle_add(self._done, generation)

    def _load_logs(self, generation=None):
        try:
            days = logs.load_days()
        except Exception:  # noqa: BLE001  an unreadable record: an empty log, not a crash
            days = []
        try:
            harness_runs = logs.load_harness_runs()
        except Exception:  # noqa: BLE001
            harness_runs = []
        GLib.idle_add(self._got_days, days, harness_runs)

    def _got_accounts(self, generation, claude, router, agy, codex_accounts):
        if generation != self._generation:
            return GLib.SOURCE_REMOVE
        self.claude, self.router, self.agy, self.codex = claude, router, agy, codex_accounts
        keys = {f"{kind}:{a['id']}" for kind, a in self._account_jobs()}
        # keep the last answer on screen while the new one is on its way
        self.results = {k: self.results.get(k) for k in keys}
        self.render_usage()
        self.render_dashboard()
        return GLib.SOURCE_REMOVE

    def _got_result(self, generation, key, result):
        if generation == self._generation:
            self.results[key] = result
            self.render_usage()
            self.render_dashboard()
        return GLib.SOURCE_REMOVE

    def _got_history(self, generation, history):
        if generation == self._generation:
            self.history = history
            self.render_usage()
            self.render_dashboard()
        return GLib.SOURCE_REMOVE

    def _got_days(self, days, harness_runs):
        self.days = days
        self.harness_runs = harness_runs
        self.days_loaded = True
        self.render_usage()
        self.render_dashboard()
        self.render_logs()
        return GLib.SOURCE_REMOVE

    def _done(self, generation):
        if generation == self._generation:
            self.busy = False
            self.updated_at = time.time()
            self._refresh_button.set_sensitive(True)
            self.render_usage()
            self.render_dashboard()
        return GLib.SOURCE_REMOVE

    def _watch_logs(self):
        """Follow MINITRON's turn log, so a model call shows up without a refresh."""
        self._monitor = None
        self._logs_pending = False
        try:
            file = Gio.File.new_for_path(str(logs.data_dir() / "memory" / "turns.jsonl"))
            self._monitor = file.monitor_file(Gio.FileMonitorFlags.NONE, None)
        except GLib.Error:
            return
        self._monitor.connect("changed", self._on_log_changed)

    def _on_log_changed(self, *_):
        if self._logs_pending:
            return
        self._logs_pending = True

        def later():
            self._logs_pending = False
            threading.Thread(target=self._load_logs, daemon=True).start()
            return GLib.SOURCE_REMOVE
        GLib.timeout_add(800, later)

    # ---- shared spend ledger ----

    def _openrouter_snapshots(self) -> list[dict]:
        out = []
        for a in self.router:
            got = self.results.get(f"openrouter:{a['id']}")
            if got and got[0] == "ok" and isinstance(got[1], dict):
                out.append(got[1])
        return out

    def _ledger(self, today: date | None = None) -> dict:
        return spend.build_ledger(
            self.days,
            harness_runs=self.harness_runs,
            api_snapshots=self._openrouter_snapshots(),
            history=self.history,
            today=today or date.today(),
        )

    # ---- the Usage page ----

    def _account_jobs(self):
        return account_jobs(self.claude, self.router, self.agy, self.codex)

    def sources(self) -> list[dict]:
        out = []
        for kind, a in self._account_jobs():
            got = self.results.get(f"{kind}:{a['id']}")
            out.append({"kind": kind, "label": a["label"], "result": got[0] if got else None,
                        "windows": got[1].get("windows") if got and got[0] == "ok" else None})
        return out

    def render_usage(self):
        now = time.time()
        box = self._usage_box
        _clear(box)
        overall = status.overall_status(self.sources(), now)
        if not self._account_jobs():
            overall = {"state": "unknown", "text": "Checking usage…"} if self.busy else overall
        group = Adw.PreferencesGroup()
        mark = Gtk.Image(icon_name=MARK_ICON, pixel_size=32, css_classes=["quota-mark"])
        if mark_class(overall["state"]):
            mark.add_css_class(mark_class(overall["state"]))
        when = (f"Updated {datetime.fromtimestamp(self.updated_at):%H:%M}" if self.updated_at else "")
        row = _row(overall["text"], "Checking…" if self.busy else when)
        row.add_css_class("quota-status")
        row.add_prefix(mark)
        group.add(row)
        box.append(group)

        many = len(self.claude) > 1
        for a in self.claude:
            title = f"Claude · {a['label']}" if many else "Claude"
            box.append(self._account_group("claude", a, title, usage.CLAUDE_USAGE_PAGE, now))
        many_agy = len(self.agy) > 1
        for a in self.agy:
            title = f"Antigravity · {a['label']}" if many_agy else "Antigravity"
            box.append(self._account_group("agy", a, title, usage.AGY_PAGE, now))
        for a in self.codex:
            box.append(self._account_group("codex", a, "Codex", codex.USAGE_PAGE, now))
        if self.router:
            many = len(self.router) > 1
            for a in self.router:
                title = f"API spend · {a['label']}" if many else "OpenRouter and Google Cloud"
                box.append(self._openrouter_group(a, title, now))
        elif self.claude or self.agy or self.codex:
            group = Adw.PreferencesGroup(title="OpenRouter and Google Cloud")
            group.add(_row("No OpenRouter key yet", "Add one in MINITRON's preferences or the extension's settings",
                           lines=2))
            box.append(group)

        box.append(self._targets_group(compact=True, now=now))
        box.append(self._spend_group())

    def _account_group(self, kind, account, title, page, now) -> Adw.PreferencesGroup:
        got = self.results.get(f"{kind}:{account['id']}")
        group = Adw.PreferencesGroup(title=title)
        link = Gtk.Button(icon_name="adw-external-link-symbolic", tooltip_text="Open usage page",
                          valign=Gtk.Align.CENTER, css_classes=["flat"])
        link.connect("clicked", lambda *_: self._open_uri(page))
        group.set_header_suffix(link)
        if got is None:
            group.add(_row("Checking usage…", suffix=Adw.Spinner()))
            return group
        result, data = got
        if result == "signed-out":
            group.add(_row("Not signed in", data, lines=2))
            return group
        if result == "error":
            row = _row("Usage unavailable", data, lines=2)
            row.add_prefix(Gtk.Image(icon_name="dialog-warning-symbolic", css_classes=["warning"]))
            group.add(row)
            return group
        group.set_description(data.get("plan") or None)
        for w in data.get("windows") or []:
            group.add(self._meter_row(w, now))
        spend_extra = data.get("spend") if kind == "claude" else None
        if spend_extra:
            text = f"{spend_extra['used']} of {spend_extra['limit']}" if spend_extra.get("limit") else f"{spend_extra['used']} spent"
            if spend_extra.get("percent") is not None:
                group.add(self._meter_row({"label": "Extra usage", "utilization": spend_extra["percent"],
                                           "api_level": spend_extra.get("level"), "detail": text}, now))
            else:
                group.add(_row("Extra usage", text))
        if data.get("note"):
            group.add(_row(data["note"], lines=2))
        if not data.get("windows") and not spend_extra and not data.get("note"):
            group.add(_row("No limits reported"))
        return group

    def _openrouter_group(self, account: dict, title: str, now: float) -> Adw.PreferencesGroup:
        got = self.results.get(f"openrouter:{account['id']}")
        group = Adw.PreferencesGroup(title=title)
        header_box = Gtk.Box(spacing=4, valign=Gtk.Align.CENTER)
        dash_btn = Gtk.Button(label="Dashboard", css_classes=["flat"])
        dash_btn.connect("clicked", lambda *_: self.show("dashboard"))
        link = Gtk.Button(icon_name="adw-external-link-symbolic", tooltip_text="Open OpenRouter activity",
                          valign=Gtk.Align.CENTER, css_classes=["flat"])
        link.connect("clicked", lambda *_: self._open_uri(usage.OPENROUTER_PAGE))
        header_box.append(dash_btn)
        header_box.append(link)
        group.set_header_suffix(header_box)

        if got is None:
            group.add(_row("Checking usage…", suffix=Adw.Spinner()))
            return group
        result, data = got
        if result == "signed-out":
            group.add(_row("No key", data, lines=2))
            return group
        if result == "error":
            row = _row("Usage unavailable", data, lines=2)
            row.add_prefix(Gtk.Image(icon_name="dialog-warning-symbolic", css_classes=["warning"]))
            group.add(row)
            return group

        tier = data.get("tier") or ""
        group.set_description(f"{tier} · MINITRON's key" if account.get("shared") else tier)

        # Only show windows when something is actually exhausted or free-tier requests apply.
        for w in data.get("windows") or []:
            group.add(self._meter_row(w, now))

        sp = data.get("spend") or {}
        or_s = sp.get("openrouter") or {}
        gc_s = sp.get("google_credits") or {}

        or_parts = []
        if or_s.get("daily") is not None:
            or_parts.append(f"{spend.fmt_usd(or_s['daily'])} today")
        if or_s.get("weekly") is not None:
            or_parts.append(f"{spend.fmt_usd(or_s['weekly'])} week")
        if or_s.get("monthly") is not None:
            or_parts.append(f"{spend.fmt_usd(or_s['monthly'])} month")
        or_row = _row("OpenRouter credits", " · ".join(or_parts) or "No spend yet",
                      _label(spend.fmt_usd(or_s.get("monthly") if or_s.get("monthly") is not None else or_s.get("total")),
                             "quota-cost", "heading"))
        or_row.add_prefix(charts.color_dot("openrouter", size=10))
        group.add(or_row)

        gc_parts = []
        if gc_s.get("daily") is not None:
            gc_parts.append(f"{spend.fmt_usd(gc_s['daily'])} today")
        if gc_s.get("weekly") is not None:
            gc_parts.append(f"{spend.fmt_usd(gc_s['weekly'])} week")
        if gc_s.get("monthly") is not None:
            gc_parts.append(f"{spend.fmt_usd(gc_s['monthly'])} month")
        gc_row = _row("Google Cloud credits (BYOK)", " · ".join(gc_parts) or "No Vertex BYOK spend yet",
                      _label(spend.fmt_usd(gc_s.get("monthly") if gc_s.get("monthly") is not None else gc_s.get("total")),
                             "quota-cost", "heading"))
        gc_row.add_prefix(charts.color_dot("google_credits", size=10))
        group.add(gc_row)

        if data.get("balance") is not None:
            sub = f"Of {spend.fmt_usd(data['credit_total'])} purchased" if data.get("credit_total") else ""
            group.add(_row("OpenRouter balance", sub, _label(spend.fmt_usd(max(0.0, data["balance"])), "quota-cost")))
        if data.get("note"):
            group.add(_row(data["note"], lines=2))
        return group

    def _meter_row(self, w: dict, now: float) -> Adw.ActionRow:
        util = w.get("utilization")
        known = isinstance(util, (int, float)) and util == util
        level = (status.judge_window(w, now) if known and w.get("total_seconds") else
                 status.max_level(status.util_level(util) if known else "ok", w.get("api_level") or "ok"))
        css = {"ok": [], "warn": ["warn"], "crit": ["crit"]}[level]
        suffix = Gtk.Box(spacing=12, valign=Gtk.Align.CENTER)
        bar = Gtk.LevelBar(min_value=0, max_value=100, value=min(100, util) if known else 0, width_request=120,
                           valign=Gtk.Align.CENTER)
        for name in ("quota-meter", *css):  # added, not replaced: Adwaita sizes the bar by "horizontal"
            bar.add_css_class(name)
        for name in ("low", "high", "full"):
            bar.remove_offset_value(name)
        suffix.append(bar)
        pct = _label(f"{round(util)}%" if known else "—", "quota-pct", "numeric", *css, xalign=1.0)
        suffix.append(pct)
        return _row(w.get("label") or "", window_caption(w, now), suffix, lines=2)

    def _targets_group(self, compact: bool, now: float) -> Adw.PreferencesGroup:
        ledger = self._ledger()
        scope = self.settings.get("target_scope", "all")
        evaluated = spend.evaluate_targets(ledger, self.settings.get("targets"), scope=scope, now=now)
        desc = spend.SCOPE_LABELS.get(scope, "All API spend")
        group = Adw.PreferencesGroup(title="Spending targets", description=desc)

        header_box = Gtk.Box(spacing=4, valign=Gtk.Align.CENTER)
        if compact:
            dash_btn = Gtk.Button(label="Graphs", css_classes=["flat"])
            dash_btn.connect("clicked", lambda *_: self.show("dashboard"))
            header_box.append(dash_btn)
        edit_btn = Gtk.Button(icon_name="document-edit-symbolic", tooltip_text="Edit spending targets",
                              css_classes=["flat"])
        edit_btn.connect("clicked", lambda *_: self.open_targets_dialog())
        header_box.append(edit_btn)
        group.set_header_suffix(header_box)

        shown = [e for e in evaluated if e["target"] > 0]
        if not shown:
            row = _row("No spending targets set", "Set daily, weekly, monthly, or yearly goals")
            row.set_activatable(True)
            row.add_suffix(Gtk.Image(icon_name="go-next-symbolic"))
            row.connect("activated", lambda *_: self.open_targets_dialog())
            group.add(row)
            return group

        sources = ledger["sources"]
        for item in shown:
            or_val = item["by_source"].get("openrouter", 0.0)
            gc_val = item["by_source"].get("google_credits", 0.0)
            parts = []
            if scope == "all":
                if or_val > 0 or gc_val == 0:
                    parts.append(f"OpenRouter {spend.fmt_usd(or_val)}")
                if gc_val > 0:
                    parts.append(f"Google Cloud {spend.fmt_usd(gc_val)}")
            if item["pace_note"]:
                parts.append(item["pace_note"])
            sub = " · ".join(parts)

            row_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6,
                              margin_top=10, margin_bottom=10, margin_start=14, margin_end=14)
            top_line = Gtk.Box(spacing=8)
            title_lbl = _label(item["label"], "heading")
            title_lbl.set_hexpand(True)
            css = [item["level"]] if item["level"] in ("warn", "crit") else []
            amount_lbl = _label(
                f"{spend.fmt_usd(item['spent'])} / {spend.fmt_usd(item['target'])}",
                "quota-cost", *css, xalign=1.0,
            )
            pct_text = f"{round(item['utilization'])}%" if item["utilization"] is not None else "—"
            pct_lbl = _label(pct_text, "quota-pct", "numeric", *css, xalign=1.0)
            top_line.append(title_lbl)
            top_line.append(amount_lbl)
            top_line.append(pct_lbl)
            row_box.append(top_line)

            bar = charts.StackedProgressBar(
                item["by_source"], item["target"], sources,
                level=item["level"], scope=scope, elapsed_fraction=item["elapsed_fraction"],
            )
            row_box.append(bar)

            if sub:
                sub_lbl = _label(sub, "caption", "dim-label")
                sub_lbl.set_wrap(True)
                row_box.append(sub_lbl)

            list_row = Gtk.ListBoxRow(activatable=False, selectable=False, child=row_box)
            group.add(list_row)
        return group

    def _spend_group(self) -> Adw.PreferencesGroup:
        today = date.today()
        group = Adw.PreferencesGroup(title="Spend by day", description="What MINITRON's model calls cost")
        if not self.days_loaded:
            group.add(_row("Reading the logs…", suffix=Adw.Spinner()))
            return group
        totals = logs.summary(self.days, today)
        group.set_header_suffix(_label(f"{logs.format_cost(totals['week'])} this week", "dim-label", "quota-cost"))
        recent = [d for d in self.days if (today - d["date"]).days < SPEND_DAYS]
        if not recent:
            group.add(_row("No model calls in the last two weeks"))
            return group
        for d in recent:
            calls = f"{d['count']} call" + ("" if d["count"] == 1 else "s")
            parts = [calls]
            if d.get("openrouter", 0) > 0:
                parts.append(f"OpenRouter {logs.format_cost(d['openrouter'])}")
            if d.get("google", 0) > 0:
                parts.append(f"Google {logs.format_cost(d['google'])}")
            row = _row(d["title"], " · ".join(parts), _label(logs.format_cost(d["total"]), "quota-cost"))
            row.add_suffix(Gtk.Image(icon_name="go-next-symbolic"))
            row.set_activatable(True)
            row.connect("activated", lambda *_: self.show("logs"))
            group.add(row)
        return group

    # ---- the Dashboard page ----

    def render_dashboard(self):
        now = time.time()
        today = date.today()
        box = self._dashboard_box
        _clear(box)

        ledger = self._ledger(today)
        sources = ledger["sources"]
        range_key = self.settings.get("range", "30d")
        scope = self.settings.get("target_scope", "all")
        targets = self.settings.get("targets") or settings.DEFAULT_TARGETS
        totals = spend.period_totals(ledger, today)
        series = spend.time_series(ledger, range_key=range_key, today=today, targets=targets, scope=scope)
        cum_series = spend.cumulative_series(ledger, range_key=range_key, today=today, targets=targets, scope=scope)
        models = spend.model_breakdown(self.days, self.harness_runs, range_key=range_key, today=today)

        # Header strip: range selector + edit targets button
        if hasattr(Adw, "WrapBox"):
            top_bar = Adw.WrapBox(child_spacing=8, line_spacing=8)
        else:
            top_bar = Gtk.Box(spacing=8, valign=Gtk.Align.CENTER)
        range_box = Gtk.Box(css_classes=["linked", "quota-range-bar"])
        short_range = {"7d": "7d", "30d": "30d", "90d": "90d", "year": "Year"}
        first_btn = None
        for key in settings.RANGES:
            btn = Gtk.ToggleButton(label=short_range[key], tooltip_text=spend.RANGE_LABELS[key],
                                   active=(key == range_key))
            if first_btn is not None:
                btn.set_group(first_btn)
            else:
                first_btn = btn
            btn.connect("toggled", lambda b, k=key: self._set_range(k) if b.get_active() else None)
            range_box.append(btn)
        range_box.set_hexpand(True)
        range_box.set_halign(Gtk.Align.START)
        top_bar.append(range_box)

        edit_btn = Gtk.Button(label="Targets…", css_classes=["pill"])
        edit_btn.connect("clicked", lambda *_: self.open_targets_dialog())
        top_bar.append(edit_btn)
        box.append(top_bar)

        # Summary KPI cards: OpenRouter vs Google Cloud credits vs Combined
        or_month = totals["monthly"].get("openrouter", 0.0)
        gc_month = totals["monthly"].get("google_credits", 0.0)
        all_month = or_month + gc_month
        or_today = totals["daily"].get("openrouter", 0.0)
        gc_today = totals["daily"].get("google_credits", 0.0)
        all_today = or_today + gc_today

        kpi_grid = Gtk.FlowBox(
            max_children_per_line=3,
            min_children_per_line=1,
            homogeneous=True,
            column_spacing=10,
            row_spacing=10,
            selection_mode=Gtk.SelectionMode.NONE,
        )
        for card in (
            self._kpi_card(
                "OpenRouter", spend.fmt_usd(or_month),
                f"This month · {spend.fmt_usd(or_today)} today", "openrouter",
            ),
            self._kpi_card(
                "Google Cloud credits", spend.fmt_usd(gc_month),
                f"This month · {spend.fmt_usd(gc_today)} today", "google_credits",
            ),
            self._kpi_card(
                "Combined spend", spend.fmt_usd(all_month),
                f"This month · {spend.fmt_usd(all_today)} today", None,
            ),
        ):
            child = Gtk.FlowBoxChild(child=card, focusable=False)
            kpi_grid.append(child)
        box.append(kpi_grid)

        # Source split card (for selected range)
        split_group = Adw.PreferencesGroup(
            title=f"Credit split · {spend.RANGE_LABELS[range_key]}",
            description="OpenRouter balance spend vs Google Cloud credits (Vertex BYOK)",
        )
        split_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, css_classes=["card", "quota-chart-card"])
        split_card.append(charts.SourceSplitChart(series["totals"], sources))
        split_card.append(_source_legend(sources, series["totals"]))
        split_group.add(split_card)
        box.append(split_group)

        # Spending targets group (daily / weekly / monthly / yearly)
        box.append(self._targets_group(compact=False, now=now))

        # Stacked spend-over-time bar chart
        bar_group = Adw.PreferencesGroup(
            title=f"Spend over time · {spend.RANGE_LABELS[range_key]}",
            description=f"{spend.fmt_usd(series['grand_total'])} total in this window",
        )
        bar_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, css_classes=["card", "quota-chart-card"])
        bar_card.append(_source_legend(sources))
        bar_card.append(charts.SpendBarChart(series))
        bar_group.add(bar_card)
        box.append(bar_group)

        # Cumulative spend vs target pace chart
        pace_desc = spend.SCOPE_LABELS.get(scope, "All API spend")
        if cum_series.get("target"):
            pace_desc += f" · target {spend.fmt_usd(cum_series['target'])}"
        pace_group = Adw.PreferencesGroup(title=cum_series["period_title"], description=pace_desc)
        pace_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, css_classes=["card", "quota-chart-card"])
        pace_card.append(charts.CumulativePaceChart(cum_series))
        pace_group.add(pace_card)
        box.append(pace_group)

        # Top models breakdown
        models_group = Adw.PreferencesGroup(
            title=f"Spend by model · {spend.RANGE_LABELS[range_key]}",
            description="Recorded locally by MINITRON and Harness",
        )
        if not models:
            models_group.add(_row("No model calls recorded in this window"))
        else:
            max_total = max(m["total"] for m in models)
            for m in models:
                row_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, css_classes=["quota-model-row"])
                top_line = Gtk.Box(spacing=8)
                name_lbl = _label(m["model"], "heading")
                name_lbl.set_ellipsize(Pango.EllipsizeMode.END)
                name_lbl.set_hexpand(True)
                cost_lbl = _label(spend.fmt_usd(m["total"]), "quota-cost", xalign=1.0)
                top_line.append(name_lbl)
                top_line.append(cost_lbl)
                row_box.append(top_line)

                row_box.append(charts.ModelBar(m, max_total, sources))

                parts = []
                if m["calls"]:
                    parts.append(f"{m['calls']} call" + ("" if m["calls"] == 1 else "s"))
                if m["openrouter"] > 0:
                    parts.append(f"OpenRouter {spend.fmt_usd(m['openrouter'])}")
                if m["google"] > 0:
                    parts.append(f"Google Cloud {spend.fmt_usd(m['google'])}")
                if parts:
                    row_box.append(_label(" · ".join(parts), "caption", "dim-label"))

                models_group.add(Gtk.ListBoxRow(activatable=False, selectable=False, child=row_box))
        box.append(models_group)

    def _kpi_card(self, title: str, value: str, subtitle: str, color_key: str | None) -> Gtk.Box:
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, css_classes=["card", "quota-metric-card"])
        head = Gtk.Box(spacing=6, valign=Gtk.Align.CENTER)
        if color_key:
            head.append(charts.color_dot(color_key, size=9))
        title_lbl = _label(title, "caption", "dim-label")
        title_lbl.set_ellipsize(Pango.EllipsizeMode.END)
        head.append(title_lbl)
        card.append(head)
        card.append(_label(value, "quota-metric-value"))
        sub_lbl = _label(subtitle, "caption", "dim-label", "quota-cost")
        sub_lbl.set_ellipsize(Pango.EllipsizeMode.END)
        card.append(sub_lbl)
        return card

    # ---- the Logs page ----

    def render_logs(self):
        today = date.today()
        days = [d for d in self.days if (today - d["date"]).days < LOG_DAYS]
        if not days:
            self._logs_stack.set_visible_child_name("empty")
            return
        box = self._logs_box
        _clear(box)
        for d in days:
            calls = f"{d['count']} call" + ("" if d["count"] == 1 else "s")
            desc_parts = [calls]
            if d.get("openrouter", 0) > 0:
                desc_parts.append(f"OpenRouter {logs.format_cost(d['openrouter'])}")
            if d.get("google", 0) > 0:
                desc_parts.append(f"Google {logs.format_cost(d['google'])}")
            group = Adw.PreferencesGroup(title=d["title"], description=" · ".join(desc_parts))
            group.set_header_suffix(_label(logs.format_cost(d["total"]), "quota-cost", "heading"))
            for g in d["groups"]:
                sub_parts = [f"{g['provider']} · {len(g['turns'])} call" + ("" if len(g["turns"]) == 1 else "s")]
                if g.get("google", 0) > 0:
                    sub_parts.append(f"Google {logs.format_cost(g['google'])}")
                if g.get("openrouter", 0) > 0 and g.get("google", 0) > 0:
                    sub_parts.append(f"OpenRouter {logs.format_cost(g['openrouter'])}")
                expander = Adw.ExpanderRow(title=g["model"], use_markup=False,
                                           subtitle=" · ".join(sub_parts))
                expander.add_suffix(_label(logs.format_cost(g["cost"]), "quota-cost"))
                for t in g["turns"][:TURNS_PER_GROUP]:
                    expander.add_row(self._turn_row(t))
                if len(g["turns"]) > TURNS_PER_GROUP:
                    expander.add_row(_row(f"{len(g['turns']) - TURNS_PER_GROUP} earlier calls not shown"))
                group.add(expander)
            if d["earlier"]:
                e = d["earlier"]
                group.add(_row("Before the log began", f"{e['provider']} · {e['model']}",
                               _label(logs.format_cost(e["cost"]), "quota-cost")))
            box.append(group)
        self._logs_stack.set_visible_child_name("list")

    def _turn_row(self, t: dict) -> Adw.ActionRow:
        parts = [f"{datetime.fromtimestamp(t['at']):%H:%M}"]
        if t.get("seconds"):
            parts.append(logs.format_seconds(t["seconds"]))
        if t.get("tokens"):
            parts.append(f"{logs.format_tokens(t['tokens'])} tokens of context")
        if t.get("google", 0) > 0:
            parts.append(f"Google {logs.format_cost(t['google'])}")
        if t.get("error"):
            parts.append("failed")
        row = _row(t.get("prompt") or t.get("title") or "No prompt", " · ".join(parts),
                   _label(logs.format_cost(t.get("cost")), "quota-cost", "dim-label"), lines=1)
        row.set_tooltip_text(t.get("prompt") or None)
        return row
