"""One look at every account, no GTK: the accounts, each one's usage fetched, and the one state.

The window runs the same pieces in worker threads; `quota-app status --json` runs `survey()` once and prints it,
for what has no Python window of its own (Quota's Plasma widget, plasma/). Credentials are read from where they
already are (the keyring, each tool's own files) and never printed.
"""
from __future__ import annotations

import json
import time
from concurrent.futures import ThreadPoolExecutor

from . import accounts, codex, status, usage


def find_accounts():
    """(claude, openrouter, agy, codex) account lists. Blocking (keyring): runs in a worker thread.
    The screenshot tool replaces it (window.find_accounts) with sample accounts."""
    gsettings = accounts.extension_settings()
    return (accounts.claude_accounts(gsettings), accounts.openrouter_accounts(gsettings),
            accounts.agy_accounts(gsettings), codex.accounts())


def fetch(kind: str, account: dict):
    """(result, data): ("ok", snapshot) | ("signed-out", message) | ("error", message)."""
    try:
        if kind == "claude":
            return "ok", usage.fetch_claude(account)
        if kind == "codex":
            return "ok", codex.fetch()
        if kind == "agy":
            from .keys import lookup
            return "ok", usage.fetch_agy(account, lookup=lookup)
        return "ok", usage.fetch_openrouter(account)
    except usage.SignedOut as error:
        return "signed-out", str(error)
    except usage.UsageError as error:
        return "error", str(error)
    except Exception as error:  # noqa: BLE001  a payload of an unexpected shape: say so, keep going
        return "error", f"Usage unavailable: {error}"


def window_line(w: dict, now: float) -> dict:
    """A window as the widget shows it: its name, how full, how serious, when it resets."""
    util = w.get("utilization")
    return {"label": w.get("label") or w.get("key") or "", "utilization": util if util is not None else -1,
            "level": status.judge_window(w, now), "resets": status.relative_reset(w.get("resets_at"), now),
            "detail": w.get("detail") or ""}


def _openrouter_message(data: dict) -> str:
    """Compact OpenRouter vs Google Cloud credits spend summary for the Plasma widget and CLI."""
    lines = []
    spent = data.get("spent") or []
    if spent:
        parts = [f"{amt} {when.lower()}" if when != "In all" else f"{amt} total" for when, amt in spent]
        lines.append("OpenRouter: " + " · ".join(parts))
    g_spent = data.get("google_spent") or []
    g_vals = ((data.get("spend") or {}).get("google_credits") or {})
    if g_spent and any((v or 0) > 0 for v in g_vals.values()):
        parts = [f"{amt} {when.lower()}" if when != "In all" else f"{amt} total" for when, amt in g_spent]
        lines.append("Google Cloud: " + " · ".join(parts))
    if data.get("balance") is not None:
        lines.append(f"Balance: {usage.money(max(0.0, data['balance']))}")
    return "\n".join(lines)


def summary(sources: list[dict], now: float | None = None) -> dict:
    """{state, text, accounts: [{kind, label, result, message, windows}]} from window.sources()' shape."""
    now = time.time() if now is None else now
    overall = status.overall_status(sources, now)
    out = []
    for s in sources:
        out.append({"kind": s["kind"], "label": s["label"], "result": s.get("result") or "",
                    "message": s.get("message", "") or "",
                    "windows": [window_line(w, now) for w in s.get("windows") or []]})
    return {"state": overall["state"], "text": overall["text"], "accounts": out, "at": now}


def account_jobs(claude, router, agy, codex_accounts):
    return [(kind, account)
            for kind, items in (("claude", claude), ("agy", agy), ("codex", codex_accounts), ("openrouter", router))
            for account in items]


def survey(now: float | None = None) -> dict:
    try:
        claude, router, agy, codex_accounts = find_accounts()
    except Exception:  # noqa: BLE001  no settings, no keyring: what is on disk
        claude, router, agy, codex_accounts = accounts.claude_accounts(), [], accounts.agy_accounts(), codex.accounts()
    jobs = account_jobs(claude, router, agy, codex_accounts)
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda job: fetch(*job), jobs))
    sources = []
    for (kind, a), (result, data) in zip(jobs, results):
        msg = data if result != "ok" else (_openrouter_message(data) if kind == "openrouter" else "")
        sources.append({"kind": kind, "label": a["label"], "result": result,
                        "message": msg,
                        "windows": data.get("windows") if result == "ok" else None})
    return summary(sources, now)


def main(argv: list[str]) -> int:
    """quota-app status [--json]"""
    if "--codex" in argv:
        result, data = fetch("codex", {})
        print(json.dumps({"result": result, "data": data}, ensure_ascii=False))
        return 0
    found = survey()
    if "--json" in argv:
        print(json.dumps(found, ensure_ascii=False))
        return 0
    print(found["text"])
    for a in found["accounts"]:
        print(f"  {a['label']} ({a['kind']}): " + (", ".join(
            f"{w['label']} {w['utilization']:.0f}%" if w['utilization'] >= 0 else w['label'] for w in a["windows"])
            or a["message"] or a["result"]))
    return 0
