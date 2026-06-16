from __future__ import annotations

import gi
import pytest

gi.require_version("Adw", "1")
gi.require_version("Gtk", "4.0")

from gi.repository import Adw  # noqa: E402

from photo_importer import app as app_mod
from photo_importer import settings as settings_mod


@pytest.fixture(autouse=True)
def _patch_settings(monkeypatch, tmp_path):
    """Redirect settings I/O to a temp file so the test never touches $HOME."""
    monkeypatch.setattr(settings_mod, "CONFIG_PATH", tmp_path / "settings.json")


def test_app_id_matches_spec():
    assert app_mod.APP_ID == "io.github.photo_importer"


def test_app_constructs_and_exposes_application_id():
    instance = app_mod.App()
    assert instance.get_application_id() == "io.github.photo_importer"


def test_constructor_loads_settings_via_settings_module(monkeypatch):
    loaded = settings_mod.AppSettings(
        destination="/example", pattern="{original}", move_mode=True
    )
    monkeypatch.setattr(app_mod.settings_mod, "load", lambda: loaded)
    instance = app_mod.App()
    assert instance._settings is loaded


def test_main_calls_app_run_with_argv(monkeypatch):
    from photo_importer import main as main_mod

    captured: dict = {}

    class _FakeApp:
        def run(self, argv):
            captured["argv"] = argv
            return 0

    monkeypatch.setattr(main_mod, "App", lambda: _FakeApp())
    rc = main_mod.main(["photo-importer", "--flag"])
    assert rc == 0
    assert captured["argv"] == ["photo-importer", "--flag"]
