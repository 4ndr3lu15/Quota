"""Read Codex's plan windows over its local app-server protocol."""

import json
import shutil
import subprocess
from pathlib import Path
from threading import Timer

from .usage import SignedOut, UsageError

USAGE_PAGE = "https://chatgpt.com/codex/settings/usage"


def executable():
    return shutil.which("codex") or shutil.which(str(Path.home() / ".local/bin/codex"))


def accounts():
    return [{"id": "local", "label": "Codex"}] if executable() else []


def normalize(result):
    primary = result["rateLimits"]
    main_id = primary.get("limitId") or "codex"
    buckets = [(main_id, primary, "")]
    for key, bucket in (result.get("rateLimitsByLimitId") or {}).items():
        if key != main_id:
            buckets.append((key, bucket, bucket.get("limitName") or key))
    windows = []
    for key, bucket, name in buckets:
        for slot in ("primary", "secondary"):
            window = bucket.get(slot)
            if not window:
                continue
            minutes = window.get("windowDurationMins")
            role = "scoped" if name else {300: "session", 10080: "weekly"}.get(minutes, "main")
            label = {300: "5-hour limit", 10080: "Weekly limit"}.get(minutes)
            if not label:
                label = f"{minutes}-minute limit" if minutes else f"{slot.title()} limit"
            used = window["usedPercent"]
            if not isinstance(used, int) or isinstance(used, bool):
                raise ValueError("Invalid Codex utilization")
            windows.append({
                "key": f"{key}:{slot}",
                "label": f"{name} · {label}" if name else label,
                "role": role,
                "utilization": max(0, min(100, used)),
                "resets_at": window.get("resetsAt"),
                "total_seconds": minutes * 60 if minutes else None,
            })
    plan = primary.get("planType")
    return {"windows": windows, "plan": plan.replace("_", " ").title() if plan and plan != "unknown" else ""}


def _request(proc, method, request_id=None, params=None):
    message = {"method": method}
    if request_id is not None:
        message["id"] = request_id
    if params is not None:
        message["params"] = params
    proc.stdin.write(json.dumps(message) + "\n")
    proc.stdin.flush()
    if request_id is None:
        return None
    for line in proc.stdout:
        reply = json.loads(line)
        if reply.get("id") == request_id:
            if "result" not in reply:
                raise UsageError("Codex could not read account usage")
            return reply["result"]
    raise UsageError("Codex app server closed or timed out")


def fetch():
    command = executable()
    if not command:
        raise UsageError("Install Codex to check its usage")
    # A neutral directory keeps project-specific Codex configuration out of the poll.
    try:
        with subprocess.Popen(
            [command, "app-server", "--listen", "stdio://"], cwd="/",
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, encoding="utf-8",
        ) as proc:
            timeout = Timer(15, proc.kill)
            timeout.start()
            try:
                _request(proc, "initialize", 1, {"clientInfo": {
                    "name": "quota", "title": "Quota", "version": "1",
                }})
                _request(proc, "initialized")
                account = _request(proc, "account/read", 2, {"refreshToken": False}).get("account")
                if not account:
                    raise SignedOut("Sign in with ChatGPT in Codex to check plan usage")
                if account.get("type") == "apiKey":
                    raise UsageError("Codex is using an API key. ChatGPT plan limits are unavailable.")
                return normalize(_request(proc, "account/rateLimits/read", 3))
            finally:
                timeout.cancel()
                proc.kill()
    except (OSError, KeyError, TypeError, ValueError, AttributeError):
        raise UsageError("Could not read usage from the Codex app server") from None
