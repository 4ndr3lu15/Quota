import sys

import pytest

from quota import codex, status, survey
from quota.usage import SignedOut


@pytest.mark.parametrize("mode", ["chatgpt", "apiKey", "signed-out"])
def test_app_server_only_reads_account_and_limits(tmp_path, monkeypatch, mode):
    script = tmp_path / "fake_app_server.py"
    script.write_text("""
import json
import sys

for line in sys.stdin:
    request = json.loads(line)
    method = request["method"]
    if method == "initialized":
        continue
    if method == "initialize":
        result = {}
    elif method == "account/read":
        assert request["params"] == {"refreshToken": False}
        result = {"account": None if MODE == "signed-out" else {"type": MODE, "email": "private"}}
    elif method == "account/rateLimits/read":
        assert MODE == "chatgpt"
        result = {"rateLimits": {"planType": "plus", "primary": {
            "usedPercent": 18, "windowDurationMins": 300, "resetsAt": 1800000000,
        }}}
    else:
        raise AssertionError(method)
    print(json.dumps({"method": "notification"}), flush=True)
    print(json.dumps({"id": request["id"], "result": result}), flush=True)
""".replace("MODE", repr(mode)))
    monkeypatch.setattr(codex, "executable", lambda: sys.executable)
    popen = codex.subprocess.Popen
    monkeypatch.setattr(codex.subprocess, "Popen", lambda args, **kw: popen([args[0], str(script)], **kw))

    if mode == "signed-out":
        with pytest.raises(SignedOut):
            codex.fetch()
    elif mode == "apiKey":
        assert survey.fetch("codex", {})[0] == "error"
    else:
        result, data = survey.fetch("codex", {})
        assert result == "ok"
        assert data == {"plan": "Plus", "windows": [{
            "key": "codex:primary", "label": "5-hour limit", "role": "session",
            "utilization": 18, "resets_at": 1800000000, "total_seconds": 18000,
        }]}


def test_scoped_window_does_not_exhaust_the_codex_account():
    main = {"planType": "plus", "secondary": {"usedPercent": 22, "windowDurationMins": 10080}}
    windows = codex.normalize({
        "rateLimits": main,
        "rateLimitsByLimitId": {
            "codex": main,
            "model": {"limitName": "Specific model", "primary": {"usedPercent": 100}},
        },
    })["windows"]
    assert [(w["key"], w["role"]) for w in windows] == [
        ("codex:secondary", "weekly"), ("model:primary", "scoped"),
    ]
    result = status.overall_status([{"kind": "codex", "result": "ok", "windows": windows}])
    assert result["state"] == "good"
