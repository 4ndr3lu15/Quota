"""Extensible API spend ledger, daily/weekly/monthly/yearly targets, history snapshots, and chart series."""
import json
from datetime import date, datetime, timedelta, timezone

import pytest

from quota import spend

TODAY = date(2026, 12, 11)  # Friday
NOW = datetime(2026, 12, 11, 12, 0, tzinfo=timezone.utc).timestamp()


def _day(d: date, or_cost: float, g_cost: float, model: str = "google/gemini-4-neon", calls: int = 2) -> dict:
    return {
        "date": d,
        "title": d.isoformat(),
        "total": or_cost + g_cost,
        "openrouter": or_cost,
        "google": g_cost,
        "sources": {"openrouter": or_cost, "google_credits": g_cost},
        "count": calls,
        "groups": [{
            "provider": "OpenRouter",
            "provider_key": "openrouter",
            "model": model,
            "cost": or_cost + g_cost,
            "openrouter": or_cost,
            "google": g_cost,
            "sources": {"openrouter": or_cost, "google_credits": g_cost},
            "turns": [{"at": NOW}] * calls,
            "tokens": None,
        }],
        "earlier": None,
        "page": None,
    }


def test_history_record_monotonic_and_persists(tmp_path):
    hist_file = tmp_path / "history.json"
    snap1 = [{"spend": {"openrouter": {"daily": 1.25}, "google_credits": {"daily": 0.40}}}]
    snap2 = [{"spend": {"openrouter": {"daily": 0.90}, "google_credits": {"daily": 0.75}}}]
    h1 = spend.record_snapshot(snap1, day=TODAY, path=hist_file)
    assert h1[TODAY.isoformat()] == {"openrouter": 1.25, "google_credits": 0.40}
    # Lower observed value never overwrites higher max for the day
    h2 = spend.record_snapshot(snap2, day=TODAY, path=hist_file)
    assert h2[TODAY.isoformat()] == {"openrouter": 1.25, "google_credits": 0.75}
    assert spend.load_history(hist_file) == h2


def test_ledger_merges_logs_harness_history_and_live_api():
    days = [
        _day(TODAY, 0.50, 0.20),
        _day(TODAY - timedelta(days=2), 1.00, 0.50),
    ]
    harness_runs = [
        {"date": TODAY, "model": "deepseek/deepseek-v4.1-flash", "cost": 0.15,
         "openrouter": 0.15, "google": 0.0, "sources": {"openrouter": 0.15, "google_credits": 0.0}},
    ]
    history = {(TODAY - timedelta(days=5)).isoformat(): {"openrouter": 2.00, "google_credits": 0.30}}
    api_snaps = [{
        "spend": {
            "openrouter": {"daily": 1.10, "weekly": 4.00, "monthly": 9.00, "total": 12.00},
            "google_credits": {"daily": 0.25, "weekly": 1.50, "monthly": 3.00, "total": 3.00},
        }
    }]
    ledger = spend.build_ledger(days, harness_runs=harness_runs, api_snapshots=api_snaps,
                                history=history, today=TODAY)
    # Today takes max(local=0.65, api=1.10) for openrouter and max(0.20, 0.25) for google_credits
    assert ledger["by_day"][TODAY]["openrouter"] == pytest.approx(1.10)
    assert ledger["by_day"][TODAY]["google_credits"] == pytest.approx(0.25)
    assert ledger["by_day"][TODAY - timedelta(days=5)]["openrouter"] == pytest.approx(2.00)

    totals = spend.period_totals(ledger, today=TODAY)
    # Monotonic invariant: daily <= weekly <= monthly <= yearly per source
    for sid in ("openrouter", "google_credits"):
        assert totals["daily"][sid] <= totals["weekly"][sid] <= totals["monthly"][sid] <= totals["yearly"][sid]
    assert totals["daily"]["openrouter"] == pytest.approx(1.10)
    assert totals["weekly"]["openrouter"] == pytest.approx(4.00)
    assert totals["monthly"]["google_credits"] == pytest.approx(3.00)


def test_evaluate_targets_periods_scopes_and_levels():
    days = [_day(TODAY, 3.0, 2.0)]
    ledger = spend.build_ledger(days, today=TODAY)
    targets = {"daily": 4.0, "weekly": 20.0, "monthly": 100.0, "yearly": 0.0}

    ev_all = {e["period"]: e for e in spend.evaluate_targets(ledger, targets, scope="all", today=TODAY, now=NOW)}
    assert ev_all["daily"]["spent"] == pytest.approx(5.0)
    assert ev_all["daily"]["level"] == "crit"
    assert "Over target" in ev_all["daily"]["pace_note"]
    assert ev_all["yearly"]["utilization"] is None and ev_all["yearly"]["target"] == 0.0

    ev_or = {e["period"]: e for e in spend.evaluate_targets(ledger, targets, scope="openrouter", today=TODAY, now=NOW)}
    assert ev_or["daily"]["spent"] == pytest.approx(3.0)
    assert ev_or["daily"]["utilization"] == pytest.approx(75.0)
    assert ev_or["daily"]["level"] == "warn"

    ev_gc = {e["period"]: e for e in spend.evaluate_targets(ledger, targets, scope="google_credits", today=TODAY, now=NOW)}
    assert ev_gc["daily"]["spent"] == pytest.approx(2.0)
    assert ev_gc["daily"]["utilization"] == pytest.approx(50.0)


def test_time_series_all_ranges():
    days = [
        _day(TODAY, 1.0, 0.5),
        _day(TODAY - timedelta(days=10), 2.0, 1.0),
        _day(date(2026, 2, 15), 4.0, 0.0),
    ]
    ledger = spend.build_ledger(days, today=TODAY)
    targets = {"daily": 5.0, "weekly": 25.0, "monthly": 100.0, "yearly": 1000.0}

    s7 = spend.time_series(ledger, "7d", TODAY, targets)
    assert len(s7["buckets"]) == 7 and s7["target_line"] == 5.0
    assert s7["grand_total"] == pytest.approx(1.5)

    s30 = spend.time_series(ledger, "30d", TODAY, targets)
    assert len(s30["buckets"]) == 30 and s30["grand_total"] == pytest.approx(4.5)

    s90 = spend.time_series(ledger, "90d", TODAY, targets)
    assert len(s90["buckets"]) == 13 and s90["target_line"] == 25.0

    syr = spend.time_series(ledger, "year", TODAY, targets)
    assert len(syr["buckets"]) == 12 and syr["target_line"] == 100.0
    assert syr["grand_total"] == pytest.approx(8.5)


def test_cumulative_series_and_model_breakdown():
    days = [
        _day(date(2026, 12, 1), 1.0, 0.5, model="google/gemini-4-neon", calls=3),
        _day(TODAY, 2.0, 0.0, model="anthropic/claude-sonnet-4.5", calls=2),
    ]
    harness = [
        {"date": TODAY, "model": "deepseek/deepseek-v4.1-flash", "cost": 0.40,
         "openrouter": 0.40, "google": 0.0, "sources": {"openrouter": 0.40, "google_credits": 0.0}},
    ]
    ledger = spend.build_ledger(days, harness_runs=harness, today=TODAY)
    cum = spend.cumulative_series(ledger, "30d", TODAY, {"monthly": 62.0})
    assert len(cum["points"]) == 31
    assert cum["points"][0]["actual"] == pytest.approx(1.5)
    assert cum["points"][10]["actual"] == pytest.approx(3.9)
    assert cum["points"][11]["actual"] is None  # future day in December
    assert cum["points"][-1]["pace"] == pytest.approx(62.0)

    models = spend.model_breakdown(days, harness, "30d", TODAY)
    assert [m["model"] for m in models] == [
        "anthropic/claude-sonnet-4.5", "google/gemini-4-neon", "deepseek/deepseek-v4.1-flash",
    ]
    assert models[1]["google"] == pytest.approx(0.5) and models[1]["openrouter"] == pytest.approx(1.0)


def test_extensible_custom_source():
    custom = spend.SpendSource("openai_api", "OpenAI API", "OpenAI", "other")
    sources = (*spend.DEFAULT_SOURCES, custom)
    ledger = spend.build_ledger(
        [],
        history={TODAY.isoformat(): {"openrouter": 1.0, "google_credits": 0.5, "openai_api": 2.25}},
        today=TODAY,
        sources=sources,
    )
    totals = spend.period_totals(ledger, TODAY)
    assert totals["daily"]["openai_api"] == pytest.approx(2.25)
    assert sum(totals["daily"].values()) == pytest.approx(3.75)
