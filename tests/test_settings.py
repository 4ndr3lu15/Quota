"""The app's small preferences file, in a throwaway config folder."""
from quota import settings


def test_defaults_save_and_load(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    loaded = settings.load()
    assert loaded["page"] == "usage"
    assert loaded["range"] == "30d"
    assert loaded["target_scope"] == "all"
    assert loaded["targets"] == settings.DEFAULT_TARGETS
    settings.save({"page": "dashboard", "range": "7d", "target_scope": "openrouter",
                   "targets": {"daily": 3.5, "weekly": 0, "monthly": 50, "yearly": 500}})
    saved = settings.load()
    assert saved["page"] == "dashboard" and saved["range"] == "7d"
    assert saved["target_scope"] == "openrouter"
    assert saved["targets"] == {"daily": 3.5, "weekly": 0.0, "monthly": 50.0, "yearly": 500.0}
    assert settings.settings_path().parent.parent == tmp_path


def test_broken_file_reads_as_defaults(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    settings.settings_path().parent.mkdir(parents=True)
    settings.settings_path().write_text("[1, 2")
    assert settings.load() == settings.DEFAULTS
    settings.settings_path().write_text("[1, 2]")
    assert settings.load() == settings.DEFAULTS
