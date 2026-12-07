"""quota-app status: the one look the Plasma widget reads, on made-up windows (no network, no keyring)."""
from quota import survey

NOW = 1_800_000_000.0


def test_summary_shapes_each_account():
    sources = [
        {"kind": "claude", "label": "Personal", "result": "ok",
         "windows": [{"key": "five_hour", "label": "5-hour", "role": "session", "utilization": 40.0,
                      "resets_at": NOW + 3600, "total_seconds": 5 * 3600, "api_level": None, "detail": None}]},
        {"kind": "openrouter", "label": "Main", "result": "signed-out", "message": "No key", "windows": None},
    ]
    out = survey.summary(sources, NOW)
    assert out["state"] in ("good", "tight", "critical") and out["text"]
    first = out["accounts"][0]
    assert first["windows"][0]["label"] == "5-hour" and first["windows"][0]["utilization"] == 40.0
    assert first["windows"][0]["resets"] and first["message"] == ""
    assert out["accounts"][1] == {"kind": "openrouter", "label": "Main", "result": "signed-out",
                                  "message": "No key", "windows": []}


def test_no_accounts_is_unknown():
    assert survey.summary([], NOW)["state"] == "unknown"


def test_survey_with_fake_accounts(monkeypatch):
    monkeypatch.setattr(survey, "find_accounts", lambda: ([{"id": "a", "label": "Work"}], [], [], []))
    monkeypatch.setattr(survey, "fetch", lambda kind, a: ("error", "offline"))
    out = survey.survey(NOW)
    assert out["accounts"][0]["message"] == "offline" and out["state"] == "unknown"


def test_cli_summary_includes_codex_for_the_plasma_widget(monkeypatch):
    monkeypatch.setattr(survey, "find_accounts", lambda: ([], [], [], [{"id": "local", "label": "Codex"}]))
    monkeypatch.setattr(survey.codex, "fetch", lambda: {"windows": [{
        "label": "Weekly limit", "role": "weekly", "utilization": 20, "resets_at": NOW + 7 * 86400,
    }]})
    out = survey.survey(NOW)
    assert out["state"] == "good"
    assert out["accounts"] == [{
        "kind": "codex", "label": "Codex", "result": "ok", "message": "", "windows": [{
            "label": "Weekly limit", "utilization": 20, "level": "ok", "resets": "Resets in 7 d", "detail": "",
        }],
    }]
