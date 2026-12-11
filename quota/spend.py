"""Extensible API spend dashboard model: OpenRouter vs Google Cloud credits, spending targets
(daily, weekly, monthly, yearly), local daily history snapshots, and chart series. No GTK.

Designed around generic `SpendSource` buckets (`openrouter`, `google_credits`, and future API
providers such as direct Anthropic/OpenAI/DeepSeek keys), so adding another provider later only
means registering a source and feeding its spend records into `build_ledger`.
"""
from __future__ import annotations

import calendar
import json
import math
import os
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from .settings import DEFAULT_TARGETS, DEVEL, TARGET_PERIODS


@dataclass(frozen=True)
class SpendSource:
    id: str
    label: str
    short_label: str
    color_key: str


OPENROUTER_SOURCE = SpendSource("openrouter", "OpenRouter", "OpenRouter", "openrouter")
GOOGLE_CREDITS_SOURCE = SpendSource("google_credits", "Google Cloud credits", "Google Cloud", "google_credits")
DEFAULT_SOURCES: tuple[SpendSource, ...] = (OPENROUTER_SOURCE, GOOGLE_CREDITS_SOURCE)

PERIOD_LABELS = {
    "daily": "Daily",
    "weekly": "Weekly",
    "monthly": "Monthly",
    "yearly": "Yearly",
}

SCOPE_LABELS = {
    "all": "All API spend",
    "openrouter": "OpenRouter only",
    "google_credits": "Google Cloud credits only",
}

RANGE_LABELS = {
    "7d": "7 days",
    "30d": "30 days",
    "90d": "90 days",
    "year": "This year",
}

MAX_HISTORY_DAYS = 400


def fmt_usd(amount: float | None) -> str:
    if amount is None or not math.isfinite(amount):
        return "—"
    if 0 < amount < 0.01:
        return "<$0.01"
    return f"${amount:.2f}"


def fmt_usd_compact(amount: float) -> str:
    if amount >= 1000:
        return f"${amount / 1000:.1f}k".replace(".0k", "k")
    if amount >= 100:
        return f"${amount:.0f}"
    if amount >= 10:
        return f"${amount:.1f}".replace(".0", "")
    return f"${amount:.2f}"


# ---- local daily snapshot history ----

def history_path() -> Path:
    base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
    return base / ("quota-devel" if DEVEL else "quota") / "history.json"


def load_history(path: Path | None = None) -> dict[str, dict[str, float]]:
    path = path or history_path()
    try:
        raw = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    days = raw.get("days") if isinstance(raw, dict) else None
    if not isinstance(days, dict):
        return {}
    out: dict[str, dict[str, float]] = {}
    for iso, values in days.items():
        if not isinstance(iso, str) or not isinstance(values, dict):
            continue
        clean = {}
        for src, amt in values.items():
            try:
                val = float(amt)
            except (TypeError, ValueError):
                continue
            if math.isfinite(val) and val >= 0:
                clean[str(src)] = val
        if clean:
            out[iso] = clean
    return out


def save_history(days: dict[str, dict[str, float]], path: Path | None = None):
    path = path or history_path()
    trimmed = dict(sorted(days.items())[-MAX_HISTORY_DAYS:])
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"version": 1, "days": trimmed}, indent=2))
    tmp.replace(path)


def sum_api_spend(snapshots: list[dict], sources: tuple[SpendSource, ...] = DEFAULT_SOURCES) -> dict[str, dict[str, float]]:
    """Aggregate live API spend ({daily, weekly, monthly, total}) across fetched accounts."""
    periods = ("daily", "weekly", "monthly", "total")
    out = {p: {s.id: 0.0 for s in sources} for p in periods}
    for snap in snapshots or []:
        spend = snap.get("spend") if isinstance(snap, dict) else None
        if not isinstance(spend, dict):
            continue
        for s in sources:
            src_data = spend.get(s.id)
            if not isinstance(src_data, dict):
                continue
            for p in periods:
                val = src_data.get(p)
                if isinstance(val, (int, float)) and math.isfinite(val) and val > 0:
                    out[p][s.id] += float(val)
    return out


def record_snapshot(snapshots: list[dict], day: date | None = None, path: Path | None = None,
                    sources: tuple[SpendSource, ...] = DEFAULT_SOURCES) -> dict[str, dict[str, float]]:
    """Record today's observed daily API spend per source (monotonic max for the day)."""
    day = day or datetime.now(timezone.utc).date()
    api = sum_api_spend(snapshots, sources)
    daily = api["daily"]
    if not any(v > 0 for v in daily.values()):
        return load_history(path)
    history = load_history(path)
    iso = day.isoformat()
    current = dict(history.get(iso) or {})
    changed = False
    for src, val in daily.items():
        if val > current.get(src, 0.0):
            current[src] = round(val, 6)
            changed = True
    if changed:
        history[iso] = current
        try:
            save_history(history, path)
        except OSError:
            pass
    return history


# ---- unified daily ledger ----

def build_ledger(
    days: list[dict],
    harness_runs: list[dict] = (),
    api_snapshots: list[dict] = (),
    history: dict[str, dict[str, float]] | None = None,
    today: date | None = None,
    sources: tuple[SpendSource, ...] = DEFAULT_SOURCES,
) -> dict:
    """Merge local logs (MINITRON + Harness), saved snapshots, and live API spend into one ledger."""
    today = today or date.today()
    source_ids = [s.id for s in sources]
    by_day: dict[date, dict[str, float]] = {}

    def add(d: date, src: str, amount: float):
        if amount <= 0 or not math.isfinite(amount):
            return
        bucket = by_day.setdefault(d, {sid: 0.0 for sid in source_ids})
        bucket[src] = bucket.get(src, 0.0) + amount

    for d in days or []:
        day_date = d.get("date")
        if not isinstance(day_date, date):
            continue
        day_sources = d.get("sources")
        if isinstance(day_sources, dict) and day_sources:
            for src, amt in day_sources.items():
                add(day_date, src, float(amt))
        else:
            # fallback for older day dicts without `sources`
            if d.get("openrouter"):
                add(day_date, "openrouter", float(d["openrouter"]))
            if d.get("google"):
                add(day_date, "google_credits", float(d["google"]))

    for run in harness_runs or []:
        run_date = run.get("date")
        if not isinstance(run_date, date):
            continue
        for src, amt in (run.get("sources") or {}).items():
            add(run_date, src, float(amt))

    for iso, values in (history or {}).items():
        try:
            hist_date = date.fromisoformat(iso)
        except ValueError:
            continue
        bucket = by_day.setdefault(hist_date, {sid: 0.0 for sid in source_ids})
        for src, amt in values.items():
            if amt > bucket.get(src, 0.0):
                bucket[src] = float(amt)

    api = sum_api_spend(api_snapshots, sources)
    if any(v > 0 for v in api["daily"].values()):
        bucket = by_day.setdefault(today, {sid: 0.0 for sid in source_ids})
        for src, amt in api["daily"].items():
            if amt > bucket.get(src, 0.0):
                bucket[src] = float(amt)

    return {"by_day": by_day, "api": api, "sources": sources}


# ---- period totals & spending targets ----

def period_bounds(period: str, now: float | None = None) -> tuple[float, float]:
    """(start_epoch, end_epoch) for a UTC calendar day, Monday-based week, month, or year."""
    d = datetime.fromtimestamp(time.time() if now is None else now, timezone.utc)
    day_start = datetime(d.year, d.month, d.day, tzinfo=timezone.utc)
    if period == "daily":
        start = day_start
        end = start + timedelta(days=1)
    elif period == "weekly":
        start = day_start - timedelta(days=d.weekday())
        end = start + timedelta(days=7)
    elif period == "monthly":
        start = datetime(d.year, d.month, 1, tzinfo=timezone.utc)
        end = datetime(d.year + d.month // 12, d.month % 12 + 1, 1, tzinfo=timezone.utc)
    else:  # yearly
        start = datetime(d.year, 1, 1, tzinfo=timezone.utc)
        end = datetime(d.year + 1, 1, 1, tzinfo=timezone.utc)
    return start.timestamp(), end.timestamp()


def _sum_range(by_day: dict[date, dict[str, float]], start_day: date, end_day: date,
               source_ids: list[str]) -> dict[str, float]:
    out = {sid: 0.0 for sid in source_ids}
    for d, values in by_day.items():
        if start_day <= d <= end_day:
            for sid in source_ids:
                out[sid] += values.get(sid, 0.0)
    return out


def period_totals(ledger: dict, today: date | None = None) -> dict[str, dict[str, float]]:
    """Authoritative {daily, weekly, monthly, yearly} -> {source_id: float}, guaranteeing
    daily <= weekly <= monthly <= yearly for every source."""
    today = today or date.today()
    by_day = ledger["by_day"]
    api = ledger["api"]
    source_ids = [s.id for s in ledger["sources"]]

    week_start = today - timedelta(days=today.weekday())
    month_start = date(today.year, today.month, 1)
    year_start = date(today.year, 1, 1)

    local_daily = _sum_range(by_day, today, today, source_ids)
    local_weekly = _sum_range(by_day, week_start, today, source_ids)
    local_monthly = _sum_range(by_day, month_start, today, source_ids)
    local_yearly = _sum_range(by_day, year_start, today, source_ids)

    daily, weekly, monthly, yearly = {}, {}, {}, {}
    for sid in source_ids:
        daily[sid] = max(local_daily[sid], api["daily"].get(sid, 0.0))
        weekly[sid] = max(local_weekly[sid], api["weekly"].get(sid, 0.0), daily[sid])
        monthly[sid] = max(local_monthly[sid], api["monthly"].get(sid, 0.0), weekly[sid])
        yearly[sid] = max(local_yearly[sid], monthly[sid])
    return {"daily": daily, "weekly": weekly, "monthly": monthly, "yearly": yearly}


def _scoped_amount(by_source: dict[str, float], scope: str) -> float:
    if scope == "all":
        return sum(by_source.values())
    return by_source.get(scope, 0.0)


def evaluate_targets(
    ledger: dict,
    targets: dict[str, float] | None = None,
    scope: str = "all",
    today: date | None = None,
    now: float | None = None,
) -> list[dict]:
    """Evaluate daily, weekly, monthly, and yearly spending targets."""
    now = time.time() if now is None else now
    today = today or datetime.fromtimestamp(now, timezone.utc).date()
    targets = {**DEFAULT_TARGETS, **(targets or {})}
    totals = period_totals(ledger, today)
    out = []
    for period in TARGET_PERIODS:
        by_source = totals[period]
        total = sum(by_source.values())
        spent = _scoped_amount(by_source, scope)
        target = float(targets.get(period, 0.0) or 0.0)
        start_ts, end_ts = period_bounds(period, now)
        span = max(1.0, end_ts - start_ts)
        elapsed = max(0.0, min(span, now - start_ts))
        frac = elapsed / span

        utilization = (spent / target * 100.0) if target > 0 else None
        remaining = (target - spent) if target > 0 else None
        projected = (spent / frac) if (spent > 0 and frac >= 0.05) else None

        level = "ok"
        pace_note = ""
        if target > 0 and utilization is not None:
            if spent >= target:
                level = "crit"
                over = spent - target
                pace_note = f"Over target by {fmt_usd(over)}" if over >= 0.005 else "Target reached"
            elif utilization >= 90:
                level = "crit"
                pace_note = f"{fmt_usd(remaining)} left"
            elif utilization >= 75:
                level = "warn"
                pace_note = f"{fmt_usd(remaining)} left"
            elif projected is not None and projected > target * 1.05:
                level = "warn" if projected < target * 1.5 else "crit"
                pace_note = f"On track for {fmt_usd(projected)}"
            elif projected is not None and projected >= target * 0.6:
                pace_note = f"On track for {fmt_usd(projected)}"
            else:
                pace_note = f"{fmt_usd(remaining)} left"

        out.append({
            "period": period,
            "label": PERIOD_LABELS[period],
            "target": target,
            "scope": scope,
            "spent": spent,
            "total": total,
            "by_source": dict(by_source),
            "utilization": utilization,
            "remaining": remaining,
            "resets_at": end_ts,
            "total_seconds": span,
            "elapsed_fraction": frac,
            "projected": projected,
            "level": level,
            "pace_note": pace_note,
        })
    return out


# ---- chart series ----

def _range_start(range_key: str, today: date) -> date:
    if range_key == "7d":
        return today - timedelta(days=6)
    if range_key == "30d":
        return today - timedelta(days=29)
    if range_key == "90d":
        return today - timedelta(days=89)
    return date(today.year, 1, 1)


def time_series(
    ledger: dict,
    range_key: str = "30d",
    today: date | None = None,
    targets: dict[str, float] | None = None,
    scope: str = "all",
) -> dict:
    """Stacked bar chart buckets for 7d (daily), 30d (daily), 90d (weekly), or year (monthly)."""
    today = today or date.today()
    by_day = ledger["by_day"]
    sources = ledger["sources"]
    source_ids = [s.id for s in sources]
    targets = targets or {}

    buckets: list[dict] = []
    target_line: float | None = None
    target_label = ""

    if range_key == "7d":
        start = today - timedelta(days=6)
        for i in range(7):
            d = start + timedelta(days=i)
            vals = {sid: by_day.get(d, {}).get(sid, 0.0) for sid in source_ids}
            buckets.append({
                "label": d.strftime("%a"),
                "full_label": d.strftime("%a, %d %b"),
                "values": vals,
                "total": sum(vals.values()),
            })
        t = float(targets.get("daily", 0) or 0)
        if t > 0:
            target_line, target_label = t, f"Daily target {fmt_usd_compact(t)}"

    elif range_key == "30d":
        start = today - timedelta(days=29)
        for i in range(30):
            d = start + timedelta(days=i)
            vals = {sid: by_day.get(d, {}).get(sid, 0.0) for sid in source_ids}
            show_lbl = (i % 5 == 0) or (i == 29)
            buckets.append({
                "label": f"{d.day} {d:%b}" if show_lbl else "",
                "full_label": d.strftime("%a, %d %b"),
                "values": vals,
                "total": sum(vals.values()),
            })
        t = float(targets.get("daily", 0) or 0)
        if t > 0:
            target_line, target_label = t, f"Daily target {fmt_usd_compact(t)}"

    elif range_key == "90d":
        this_monday = today - timedelta(days=today.weekday())
        first_monday = this_monday - timedelta(weeks=12)
        for w in range(13):
            w_start = first_monday + timedelta(weeks=w)
            w_end = min(today, w_start + timedelta(days=6))
            vals = _sum_range(by_day, w_start, w_end, source_ids)
            show_lbl = (w % 2 == 0) or (w == 12)
            buckets.append({
                "label": f"{w_start.day} {w_start:%b}" if show_lbl else "",
                "full_label": f"Week of {w_start:%d %b} – {w_end:%d %b}",
                "values": vals,
                "total": sum(vals.values()),
            })
        t = float(targets.get("weekly", 0) or 0)
        if t > 0:
            target_line, target_label = t, f"Weekly target {fmt_usd_compact(t)}"

    else:  # year
        for month in range(1, 13):
            m_start = date(today.year, month, 1)
            m_last = date(today.year, month, calendar.monthrange(today.year, month)[1])
            vals = _sum_range(by_day, m_start, min(today, m_last), source_ids) if m_start <= today else {
                sid: 0.0 for sid in source_ids}
            buckets.append({
                "label": m_start.strftime("%b"),
                "full_label": m_start.strftime("%B %Y"),
                "values": vals,
                "total": sum(vals.values()),
            })
        t = float(targets.get("monthly", 0) or 0)
        if t > 0:
            target_line, target_label = t, f"Monthly target {fmt_usd_compact(t)}"

    totals = {sid: sum(b["values"][sid] for b in buckets) for sid in source_ids}
    grand_total = sum(totals.values())
    return {
        "range": range_key,
        "buckets": buckets,
        "target_line": target_line,
        "target_label": target_label,
        "totals": totals,
        "grand_total": grand_total,
        "sources": sources,
        "scope": scope,
    }


def cumulative_series(
    ledger: dict,
    range_key: str = "30d",
    today: date | None = None,
    targets: dict[str, float] | None = None,
    scope: str = "all",
) -> dict:
    """Cumulative spend over the active period vs a linear target pace line."""
    today = today or date.today()
    by_day = ledger["by_day"]
    sources = ledger["sources"]
    source_ids = [s.id for s in sources]
    targets = targets or {}

    points: list[dict] = []
    if range_key == "7d":
        start = today - timedelta(days=today.weekday())
        target = float(targets.get("weekly", 0) or 0) or None
        period_title = "This week vs weekly target"
        running = {sid: 0.0 for sid in source_ids}
        total_slots = 7
        current_slot = today.weekday()
        for i in range(7):
            d = start + timedelta(days=i)
            if d <= today:
                for sid in source_ids:
                    running[sid] += by_day.get(d, {}).get(sid, 0.0)
                by_src = dict(running)
                actual = _scoped_amount(by_src, scope)
            else:
                by_src, actual = None, None
            pace = (target * (i + 1) / total_slots) if target else None
            points.append({"label": d.strftime("%a"), "full_label": d.strftime("%a, %d %b"),
                           "actual": actual, "total": sum(by_src.values()) if by_src else None,
                           "by_source": by_src, "pace": pace})
    elif range_key == "year":
        target = float(targets.get("yearly", 0) or 0) or None
        period_title = f"{today.year} vs yearly target"
        running = {sid: 0.0 for sid in source_ids}
        total_slots = 12
        current_slot = today.month - 1
        for month in range(1, 13):
            m_start = date(today.year, month, 1)
            m_end = date(today.year, month, calendar.monthrange(today.year, month)[1])
            if month <= today.month:
                vals = _sum_range(by_day, m_start, min(today, m_end), source_ids)
                for sid in source_ids:
                    running[sid] += vals[sid]
                by_src = dict(running)
                actual = _scoped_amount(by_src, scope)
            else:
                by_src, actual = None, None
            pace = (target * month / total_slots) if target else None
            points.append({"label": m_start.strftime("%b"), "full_label": m_start.strftime("%B %Y"),
                           "actual": actual, "total": sum(by_src.values()) if by_src else None,
                           "by_source": by_src, "pace": pace})
    else:
        # 30d and 90d both show current month's day-by-day cumulative pace vs monthly target
        days_in_month = calendar.monthrange(today.year, today.month)[1]
        target = float(targets.get("monthly", 0) or 0) or None
        period_title = f"{today:%B} vs monthly target"
        running = {sid: 0.0 for sid in source_ids}
        total_slots = days_in_month
        current_slot = today.day - 1
        for day_num in range(1, days_in_month + 1):
            d = date(today.year, today.month, day_num)
            if d <= today:
                for sid in source_ids:
                    running[sid] += by_day.get(d, {}).get(sid, 0.0)
                by_src = dict(running)
                actual = _scoped_amount(by_src, scope)
            else:
                by_src, actual = None, None
            pace = (target * day_num / total_slots) if target else None
            show_lbl = day_num in (1, 10, 20, days_in_month)
            points.append({"label": str(day_num) if show_lbl else "", "full_label": d.strftime("%a, %d %b"),
                           "actual": actual, "total": sum(by_src.values()) if by_src else None,
                           "by_source": by_src, "pace": pace})

    return {
        "period_title": period_title,
        "points": points,
        "total_slots": total_slots,
        "current_slot": current_slot,
        "target": target,
        "scope": scope,
        "sources": sources,
    }


def model_breakdown(
    days: list[dict],
    harness_runs: list[dict] = (),
    range_key: str = "30d",
    today: date | None = None,
    limit: int = 7,
) -> list[dict]:
    """Top API models in the selected range, split by OpenRouter vs Google Cloud credits."""
    today = today or date.today()
    start = _range_start(range_key, today)
    models: dict[str, dict] = {}

    def record(model: str, or_cost: float, g_cost: float, calls: int):
        total = or_cost + g_cost
        if total <= 0:
            return
        entry = models.setdefault(model, {
            "model": model, "total": 0.0, "openrouter": 0.0, "google": 0.0,
            "sources": {"openrouter": 0.0, "google_credits": 0.0}, "calls": 0,
        })
        entry["total"] += total
        entry["openrouter"] += or_cost
        entry["google"] += g_cost
        entry["sources"]["openrouter"] += or_cost
        entry["sources"]["google_credits"] += g_cost
        entry["calls"] += calls

    for d in days or []:
        day_date = d.get("date")
        if not isinstance(day_date, date) or day_date < start or day_date > today:
            continue
        for g in d.get("groups") or []:
            or_c = float(g.get("openrouter") or 0.0)
            g_c = float(g.get("google") or 0.0)
            if or_c + g_c > 0:
                record(g.get("model") or "Default model", or_c, g_c, len(g.get("turns") or []))
        earlier = d.get("earlier")
        if earlier:
            or_c = float(earlier.get("openrouter") or 0.0)
            g_c = float(earlier.get("google") or 0.0)
            if or_c + g_c > 0:
                record(earlier.get("model") or "Default model", or_c, g_c, 0)

    for run in harness_runs or []:
        run_date = run.get("date")
        if not isinstance(run_date, date) or run_date < start or run_date > today:
            continue
        record(run.get("model") or "Default model", float(run.get("openrouter") or 0.0),
               float(run.get("google") or 0.0), 1)

    ranked = sorted(models.values(), key=lambda m: -m["total"])
    if len(ranked) <= limit:
        return ranked
    top = ranked[:limit - 1]
    rest = ranked[limit - 1:]
    other_or = sum(m["openrouter"] for m in rest)
    other_g = sum(m["google"] for m in rest)
    top.append({
        "model": f"Other ({len(rest)} models)",
        "total": other_or + other_g,
        "openrouter": other_or,
        "google": other_g,
        "sources": {"openrouter": other_or, "google_credits": other_g},
        "calls": sum(m["calls"] for m in rest),
    })
    return top
