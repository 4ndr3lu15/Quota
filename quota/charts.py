"""Native GTK 4 + Cairo charts for Quota's spend dashboard.

Every chart respects GNOME's light and dark styles, uses tabular numerals, draws clean gridlines
and rounded bars/curves, and exposes tooltips on hover for exact values.
"""
from __future__ import annotations

import math

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("PangoCairo", "1.0")

from gi.repository import Adw, Gtk, Pango, PangoCairo  # noqa: E402

from . import spend  # noqa: E402

# Named semantic palette for spend sources (works well in both light and dark Adwaita themes).
SOURCE_PALETTE_LIGHT = {
    "openrouter": (0.208, 0.518, 0.894),      # Adwaita blue
    "google_credits": (0.149, 0.635, 0.412),  # Adwaita green
    "other": (0.569, 0.255, 0.675),           # Adwaita purple (future providers)
}
SOURCE_PALETTE_DARK = {
    "openrouter": (0.384, 0.627, 0.918),
    "google_credits": (0.341, 0.890, 0.537),
    "other": (0.753, 0.380, 0.796),
}

LEVEL_COLORS_LIGHT = {
    "warn": (0.780, 0.490, 0.040),
    "crit": (0.753, 0.110, 0.157),
}
LEVEL_COLORS_DARK = {
    "warn": (0.973, 0.894, 0.361),
    "crit": (0.965, 0.380, 0.318),
}


def is_dark() -> bool:
    return Adw.StyleManager.get_default().get_dark()


def source_rgb(color_key: str) -> tuple[float, float, float]:
    palette = SOURCE_PALETTE_DARK if is_dark() else SOURCE_PALETTE_LIGHT
    if color_key in palette:
        return palette[color_key]
    return palette["other"]


def level_rgb(level: str) -> tuple[float, float, float] | None:
    palette = LEVEL_COLORS_DARK if is_dark() else LEVEL_COLORS_LIGHT
    return palette.get(level)


def _rounded_rect(cr, x: float, y: float, w: float, h: float, r: float):
    if w <= 0 or h <= 0:
        return
    r = min(r, w / 2, h / 2)
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    cr.arc(x + r, y + r, r, math.pi, 1.5 * math.pi)
    cr.close_path()


def _rounded_top(cr, x: float, y: float, w: float, h: float, r: float):
    if w <= 0 or h <= 0:
        return
    r = min(r, w / 2, h)
    cr.new_sub_path()
    cr.move_to(x, y + h)
    cr.line_to(x, y + r)
    cr.arc(x + r, y + r, r, math.pi, 1.5 * math.pi)
    cr.arc(x + w - r, y + r, r, 1.5 * math.pi, 2 * math.pi)
    cr.line_to(x + w, y + h)
    cr.close_path()


def _nice_top(value: float) -> float:
    if value <= 0:
        return 1.0
    exp = math.floor(math.log10(value))
    base = 10 ** exp
    frac = value / base
    for step in (1.0, 1.2, 1.5, 2.0, 2.5, 3.0, 4.0, 5.0, 6.0, 8.0, 10.0):
        if frac <= step:
            return step * base
    return 10 * base


def _layout(cr, text: str, size: str = "Sans 8.5") -> tuple[Pango.Layout, int, int]:
    layout = PangoCairo.create_layout(cr)
    layout.set_font_description(Pango.FontDescription.from_string(size))
    layout.set_text(text, -1)
    _ink, logical = layout.get_pixel_extents()
    return layout, logical.width, logical.height


def color_dot(color_key: str, size: int = 10) -> Gtk.DrawingArea:
    """A crisp legend dot matching the chart's source color."""
    dot = Gtk.DrawingArea(content_width=size, content_height=size, valign=Gtk.Align.CENTER)

    def draw(_area, cr, w, h):
        r, g, b = source_rgb(color_key)
        cr.set_source_rgba(r, g, b, 1.0)
        cr.arc(w / 2, h / 2, min(w, h) / 2, 0, math.tau)
        cr.fill()

    dot.set_draw_func(draw)
    style = Adw.StyleManager.get_default()
    style.connect("notify::dark", lambda *_: dot.queue_draw())
    return dot


class StackedProgressBar(Gtk.DrawingArea):
    """Compact horizontal bar showing OpenRouter + Google Cloud credits segments against a target."""

    def __init__(self, by_source: dict[str, float], target: float, sources: tuple[spend.SpendSource, ...],
                 level: str = "ok", scope: str = "all", elapsed_fraction: float | None = None):
        super().__init__(content_height=10, hexpand=True, valign=Gtk.Align.CENTER)
        self.by_source = dict(by_source)
        self.target = float(target or 0.0)
        self.sources = sources
        self.level = level
        self.scope = scope
        self.elapsed_fraction = elapsed_fraction
        self.set_draw_func(self._draw)
        Adw.StyleManager.get_default().connect("notify::dark", lambda *_: self.queue_draw())

    def _draw(self, _area, cr, width, height):
        if width <= 0 or height <= 0:
            return
        fg = self.get_color()
        bar_h = min(8.0, height - 2.0)
        y = (height - bar_h) / 2.0
        radius = bar_h / 2.0

        # track
        _rounded_rect(cr, 0, y, width, bar_h, radius)
        cr.set_source_rgba(fg.red, fg.green, fg.blue, 0.13)
        cr.fill()

        if self.target <= 0:
            return

        if self.scope == "all":
            segs = [(s, max(0.0, self.by_source.get(s.id, 0.0))) for s in self.sources]
        else:
            segs = [(s, max(0.0, self.by_source.get(s.id, 0.0))) for s in self.sources if s.id == self.scope]
        total = sum(v for _, v in segs)
        if total > 0:
            cr.save()
            _rounded_rect(cr, 0, y, width, bar_h, radius)
            cr.clip()
            fill_w = min(width, width * (total / self.target))
            x = 0.0
            for s, val in segs:
                if val <= 0:
                    continue
                seg_w = fill_w * (val / total)
                r, g, b = source_rgb(s.color_key)
                cr.set_source_rgba(r, g, b, 0.95)
                cr.rectangle(x, y, seg_w + 0.5, bar_h)
                cr.fill()
                x += seg_w
            # subtle alert tint rim when over target
            if total >= self.target:
                alert = level_rgb("crit")
                if alert:
                    cr.set_source_rgba(*alert, 0.35)
                    cr.rectangle(0, y, width, bar_h)
                    cr.fill()
            cr.restore()

        # elapsed-time tick mark (where linear pace sits right now)
        if self.elapsed_fraction is not None and 0.02 < self.elapsed_fraction < 0.98:
            tx = round(width * self.elapsed_fraction) + 0.5
            cr.set_source_rgba(fg.red, fg.green, fg.blue, 0.55)
            cr.set_line_width(1.5)
            cr.move_to(tx, 0.5)
            cr.line_to(tx, height - 0.5)
            cr.stroke()


class SpendBarChart(Gtk.DrawingArea):
    """Stacked bar chart of API spend over time, with an optional dashed target line and tooltips."""

    def __init__(self, series: dict):
        super().__init__(content_height=196, hexpand=True, has_tooltip=True)
        self.series = series
        self._left = 44.0
        self._right = 8.0
        self._top = 14.0
        self._bottom = 26.0
        self.set_draw_func(self._draw)
        self.connect("query-tooltip", self._on_tooltip)
        Adw.StyleManager.get_default().connect("notify::dark", lambda *_: self.queue_draw())
        self.update_property([Gtk.AccessibleProperty.LABEL], ["API spend over time"])

    def _plot_rect(self, width: int, height: int):
        pw = max(1.0, width - self._left - self._right)
        ph = max(1.0, height - self._top - self._bottom)
        return self._left, self._top, pw, ph

    def _draw(self, _area, cr, width, height):
        buckets = self.series.get("buckets") or []
        sources = self.series.get("sources") or ()
        if not buckets:
            return
        fg = self.get_color()
        x0, y0, pw, ph = self._plot_rect(width, height)
        baseline = y0 + ph

        max_bar = max((b["total"] for b in buckets), default=0.0)
        target_line = self.series.get("target_line")
        raw_top = max(max_bar, target_line or 0.0)
        top = _nice_top(raw_top * 1.12) if raw_top > 0 else 1.0

        # horizontal gridlines + y-axis labels
        for step in (0.0, 0.5, 1.0):
            val = top * step
            y = baseline - ph * step
            cr.set_source_rgba(fg.red, fg.green, fg.blue, 0.16 if step == 0 else 0.09)
            cr.set_line_width(1.0)
            cr.move_to(x0, round(y) + 0.5)
            cr.line_to(x0 + pw, round(y) + 0.5)
            cr.stroke()
            lbl, lw, lh = _layout(cr, spend.fmt_usd_compact(val), "Sans 8")
            cr.set_source_rgba(fg.red, fg.green, fg.blue, 0.55)
            cr.move_to(max(0.0, x0 - lw - 6), y - lh / 2)
            PangoCairo.show_layout(cr, lbl)

        # bars
        n = len(buckets)
        slot = pw / max(1, n)
        gap = 2.0 if n <= 16 else 1.5
        bar_w = max(3.0, min(32.0, slot - gap * 2))

        for i, b in enumerate(buckets):
            bx = x0 + i * slot + (slot - bar_w) / 2.0
            vals = b["values"]
            non_zero = [(s, vals.get(s.id, 0.0)) for s in sources if vals.get(s.id, 0.0) > 0]
            cur_y = baseline
            for idx, (s, v) in enumerate(non_zero):
                seg_h = max(1.5, ph * (v / top))
                cur_y -= seg_h
                r, g, bl = source_rgb(s.color_key)
                cr.set_source_rgba(r, g, bl, 0.92)
                if idx == len(non_zero) - 1:
                    _rounded_top(cr, bx, cur_y, bar_w, seg_h, min(4.0, bar_w / 2))
                else:
                    cr.rectangle(bx, cur_y, bar_w, seg_h + 0.5)
                cr.fill()

            if b.get("label"):
                lbl, lw, _lh = _layout(cr, b["label"], "Sans 8")
                cr.set_source_rgba(fg.red, fg.green, fg.blue, 0.58)
                lx = min(max(x0, x0 + i * slot + (slot - lw) / 2.0), width - lw - 2)
                cr.move_to(lx, baseline + 6)
                PangoCairo.show_layout(cr, lbl)

        # target line
        if target_line and target_line > 0:
            ty = baseline - ph * (target_line / top)
            cr.set_source_rgba(fg.red, fg.green, fg.blue, 0.58)
            cr.set_line_width(1.2)
            cr.set_dash([4.0, 4.0])
            cr.move_to(x0, round(ty) + 0.5)
            cr.line_to(x0 + pw, round(ty) + 0.5)
            cr.stroke()
            cr.set_dash([])
            if self.series.get("target_label"):
                lbl, lw, lh = _layout(cr, self.series["target_label"], "Sans 8")
                cr.set_source_rgba(fg.red, fg.green, fg.blue, 0.72)
                ly = ty - lh - 2 if ty - lh - 2 >= 2 else ty + 3
                cr.move_to(x0 + pw - lw - 2, ly)
                PangoCairo.show_layout(cr, lbl)

    def _on_tooltip(self, _area, x, _y, _keyboard, tooltip) -> bool:
        buckets = self.series.get("buckets") or []
        sources = self.series.get("sources") or ()
        if not buckets:
            return False
        x0, _y0, pw, _ph = self._plot_rect(self.get_width(), self.get_height())
        if x < x0 or x > x0 + pw:
            return False
        idx = int((x - x0) / (pw / len(buckets)))
        if not (0 <= idx < len(buckets)):
            return False
        b = buckets[idx]
        lines = [f"{b['full_label']}: {spend.fmt_usd(b['total'])}"]
        for s in sources:
            val = b["values"].get(s.id, 0.0)
            if val > 0:
                lines.append(f"  {s.label}: {spend.fmt_usd(val)}")
        tooltip.set_text("\n".join(lines))
        return True


class CumulativePaceChart(Gtk.DrawingArea):
    """Cumulative spend curve over the current period against the linear spending target pace."""

    def __init__(self, series: dict):
        super().__init__(content_height=180, hexpand=True, has_tooltip=True)
        self.series = series
        self._left = 44.0
        self._right = 12.0
        self._top = 14.0
        self._bottom = 26.0
        self.set_draw_func(self._draw)
        self.connect("query-tooltip", self._on_tooltip)
        Adw.StyleManager.get_default().connect("notify::dark", lambda *_: self.queue_draw())
        self.update_property([Gtk.AccessibleProperty.LABEL], ["Cumulative spend against target pace"])

    def _plot_rect(self, width: int, height: int):
        pw = max(1.0, width - self._left - self._right)
        ph = max(1.0, height - self._top - self._bottom)
        return self._left, self._top, pw, ph

    def _draw(self, _area, cr, width, height):
        points = self.series.get("points") or []
        if not points:
            return
        fg = self.get_color()
        x0, y0, pw, ph = self._plot_rect(width, height)
        baseline = y0 + ph
        target = self.series.get("target")
        scope = self.series.get("scope", "all")

        actuals = [p["actual"] for p in points if p["actual"] is not None]
        raw_top = max(max(actuals, default=0.0), target or 0.0)
        top = _nice_top(raw_top * 1.12) if raw_top > 0 else 1.0

        def px(i: int) -> float:
            return x0 + (pw * i / max(1, len(points) - 1)) if len(points) > 1 else x0 + pw / 2

        def py(val: float) -> float:
            return baseline - ph * (val / top)

        # gridlines
        for step in (0.0, 0.5, 1.0):
            val = top * step
            y = baseline - ph * step
            cr.set_source_rgba(fg.red, fg.green, fg.blue, 0.16 if step == 0 else 0.09)
            cr.set_line_width(1.0)
            cr.move_to(x0, round(y) + 0.5)
            cr.line_to(x0 + pw, round(y) + 0.5)
            cr.stroke()
            lbl, lw, lh = _layout(cr, spend.fmt_usd_compact(val), "Sans 8")
            cr.set_source_rgba(fg.red, fg.green, fg.blue, 0.55)
            cr.move_to(max(0.0, x0 - lw - 6), y - lh / 2)
            PangoCairo.show_layout(cr, lbl)

        # target cap line + diagonal linear pace guide
        if target and target > 0:
            ty = py(target)
            cr.set_source_rgba(fg.red, fg.green, fg.blue, 0.35)
            cr.set_line_width(1.0)
            cr.set_dash([3.0, 4.0])
            cr.move_to(x0, round(ty) + 0.5)
            cr.line_to(x0 + pw, round(ty) + 0.5)
            cr.stroke()

            cr.set_source_rgba(fg.red, fg.green, fg.blue, 0.52)
            cr.set_line_width(1.25)
            cr.set_dash([5.0, 4.0])
            cr.move_to(x0, baseline)
            cr.line_to(x0 + pw, ty)
            cr.stroke()
            cr.set_dash([])

            lbl, lw, lh = _layout(cr, f"Target {spend.fmt_usd_compact(target)}", "Sans 8")
            cr.set_source_rgba(fg.red, fg.green, fg.blue, 0.68)
            cr.move_to(x0 + pw - lw - 2, max(2.0, ty - lh - 2))
            PangoCairo.show_layout(cr, lbl)

        # cumulative actual area + line
        line_color = source_rgb(scope if scope != "all" else "openrouter")
        active = [(i, p["actual"]) for i, p in enumerate(points) if p["actual"] is not None]
        if active:
            cr.new_path()
            cr.move_to(px(active[0][0]), baseline)
            for i, val in active:
                cr.line_to(px(i), py(val))
            cr.line_to(px(active[-1][0]), baseline)
            cr.close_path()
            cr.set_source_rgba(*line_color, 0.16)
            cr.fill()

            cr.new_path()
            for idx, (i, val) in enumerate(active):
                if idx == 0:
                    cr.move_to(px(i), py(val))
                else:
                    cr.line_to(px(i), py(val))
            cr.set_source_rgba(*line_color, 0.95)
            cr.set_line_width(2.2)
            cr.set_line_join(1)  # ROUND
            cr.stroke()

            # latest point dot
            last_i, last_val = active[-1]
            cr.arc(px(last_i), py(last_val), 3.6, 0, math.tau)
            cr.set_source_rgba(*line_color, 1.0)
            cr.fill()

        # x-axis labels
        for i, p in enumerate(points):
            if p.get("label"):
                lbl, lw, _lh = _layout(cr, p["label"], "Sans 8")
                cr.set_source_rgba(fg.red, fg.green, fg.blue, 0.58)
                lx = min(max(x0, px(i) - lw / 2.0), width - lw - 2)
                cr.move_to(lx, baseline + 6)
                PangoCairo.show_layout(cr, lbl)

    def _on_tooltip(self, _area, x, _y, _keyboard, tooltip) -> bool:
        points = self.series.get("points") or []
        if not points:
            return False
        x0, _y0, pw, _ph = self._plot_rect(self.get_width(), self.get_height())
        if x < x0 or x > x0 + pw:
            return False
        frac = (x - x0) / max(1.0, pw)
        idx = min(len(points) - 1, max(0, round(frac * (len(points) - 1))))
        p = points[idx]
        lines = [p["full_label"]]
        if p["actual"] is not None:
            lines.append(f"Cumulative spend: {spend.fmt_usd(p['actual'])}")
            by_src = p.get("by_source") or {}
            for s in self.series.get("sources") or ():
                if by_src.get(s.id, 0.0) > 0:
                    lines.append(f"  {s.label}: {spend.fmt_usd(by_src[s.id])}")
        if p.get("pace") is not None:
            lines.append(f"Target pace: {spend.fmt_usd(p['pace'])}")
        tooltip.set_text("\n".join(lines))
        return True


class SourceSplitChart(Gtk.DrawingArea):
    """Horizontal stacked share bar comparing OpenRouter vs Google Cloud credits (and future sources)."""

    def __init__(self, totals: dict[str, float], sources: tuple[spend.SpendSource, ...]):
        super().__init__(content_height=18, hexpand=True, has_tooltip=True)
        self.totals = dict(totals)
        self.sources = sources
        self.set_draw_func(self._draw)
        self.connect("query-tooltip", self._on_tooltip)
        Adw.StyleManager.get_default().connect("notify::dark", lambda *_: self.queue_draw())

    def _draw(self, _area, cr, width, height):
        if width <= 0 or height <= 0:
            return
        fg = self.get_color()
        bar_h = min(14.0, height)
        y = (height - bar_h) / 2.0
        radius = bar_h / 2.0

        _rounded_rect(cr, 0, y, width, bar_h, radius)
        cr.set_source_rgba(fg.red, fg.green, fg.blue, 0.12)
        cr.fill()

        total = sum(max(0.0, self.totals.get(s.id, 0.0)) for s in self.sources)
        if total <= 0:
            return

        cr.save()
        _rounded_rect(cr, 0, y, width, bar_h, radius)
        cr.clip()
        x = 0.0
        for s in self.sources:
            val = max(0.0, self.totals.get(s.id, 0.0))
            if val <= 0:
                continue
            seg_w = width * (val / total)
            r, g, b = source_rgb(s.color_key)
            cr.set_source_rgba(r, g, b, 0.94)
            cr.rectangle(x, y, seg_w + 0.5, bar_h)
            cr.fill()
            x += seg_w
        cr.restore()

    def _on_tooltip(self, _area, _x, _y, _keyboard, tooltip) -> bool:
        total = sum(max(0.0, self.totals.get(s.id, 0.0)) for s in self.sources)
        if total <= 0:
            return False
        lines = []
        for s in self.sources:
            val = max(0.0, self.totals.get(s.id, 0.0))
            pct = val / total * 100
            lines.append(f"{s.label}: {spend.fmt_usd(val)} ({pct:.0f}%)")
        tooltip.set_text("\n".join(lines))
        return True


class ModelBar(Gtk.DrawingArea):
    """Thin horizontal stacked bar for one model's share relative to the top model."""

    def __init__(self, entry: dict, max_total: float, sources: tuple[spend.SpendSource, ...]):
        super().__init__(content_height=6, hexpand=True)
        self.entry = entry
        self.max_total = max(1e-9, max_total)
        self.sources = sources
        self.set_draw_func(self._draw)
        Adw.StyleManager.get_default().connect("notify::dark", lambda *_: self.queue_draw())

    def _draw(self, _area, cr, width, height):
        if width <= 0 or height <= 0:
            return
        fg = self.get_color()
        radius = height / 2.0
        _rounded_rect(cr, 0, 0, width, height, radius)
        cr.set_source_rgba(fg.red, fg.green, fg.blue, 0.10)
        cr.fill()

        total = float(self.entry.get("total") or 0.0)
        if total <= 0:
            return
        fill_w = min(width, width * (total / self.max_total))
        cr.save()
        _rounded_rect(cr, 0, 0, width, height, radius)
        cr.clip()
        x = 0.0
        by_src = self.entry.get("sources") or {}
        for s in self.sources:
            val = max(0.0, float(by_src.get(s.id) or 0.0))
            if val <= 0:
                continue
            seg_w = fill_w * (val / total)
            r, g, b = source_rgb(s.color_key)
            cr.set_source_rgba(r, g, b, 0.92)
            cr.rectangle(x, 0, seg_w + 0.5, height)
            cr.fill()
            x += seg_w
        cr.restore()
