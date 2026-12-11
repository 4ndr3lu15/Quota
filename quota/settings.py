"""A small JSON file of preferences, under ~/.config/quota while running from source. No GTK."""
import json
import math
import os
from pathlib import Path

DEVEL = os.environ.get("QUOTA_DEVEL") == "1"
TARGET_PERIODS = ("daily", "weekly", "monthly", "yearly")
TARGET_SCOPES = ("all", "openrouter", "google_credits")
RANGES = ("7d", "30d", "90d", "year")
DEFAULT_TARGETS = {"daily": 5.0, "weekly": 25.0, "monthly": 100.0, "yearly": 1000.0}
DEFAULTS = {
    "page": "usage",
    "range": "30d",
    "targets": dict(DEFAULT_TARGETS),
    "target_scope": "all",
}


def settings_path() -> Path:
    base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / ("quota-devel" if DEVEL else "quota") / "settings.json"


def normalize_targets(raw) -> dict[str, float]:
    out = dict(DEFAULT_TARGETS)
    if not isinstance(raw, dict):
        return out
    for period in TARGET_PERIODS:
        if period not in raw:
            continue
        try:
            value = float(raw[period])
        except (TypeError, ValueError):
            continue
        if math.isfinite(value) and value >= 0:
            out[period] = round(value, 2)
    return out


def load() -> dict:
    try:
        stored = json.loads(settings_path().read_text())
    except (OSError, ValueError):
        stored = {}
    if not isinstance(stored, dict):
        stored = {}
    merged = {**DEFAULTS, **stored}
    merged["targets"] = normalize_targets(stored.get("targets"))
    if merged.get("target_scope") not in TARGET_SCOPES:
        merged["target_scope"] = DEFAULTS["target_scope"]
    if merged.get("range") not in RANGES:
        merged["range"] = DEFAULTS["range"]
    return merged


def save(settings: dict):
    path = settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(settings, indent=2))
    tmp.replace(path)
