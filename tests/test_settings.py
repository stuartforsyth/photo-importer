from __future__ import annotations

import json

import pytest

from photo_importer import settings as settings_mod
from photo_importer.settings import AppSettings, StreamRoute, load, save


@pytest.fixture
def config_path(tmp_path, monkeypatch):
    p = tmp_path / "settings.json"
    monkeypatch.setattr(settings_mod, "CONFIG_PATH", p)
    return p


def test_defaults_match_fr26():
    defaults = AppSettings()
    assert defaults.destination == ""
    assert defaults.pattern == (
        "{year}/{month}-{day}/{year}{month}{day}_{hour}{minute}{second}_{original}"
    )
    assert defaults.move_mode is False


def test_load_missing_file_returns_defaults(config_path):
    assert not config_path.exists()
    assert load() == AppSettings()


def test_save_and_load_roundtrip(config_path):
    original = AppSettings(
        destination="/home/u/Photos",
        pattern="{year}/{original}",
        move_mode=True,
    )
    save(original)
    assert load() == original


def test_save_creates_parent_directories(tmp_path, monkeypatch):
    nested = tmp_path / "a" / "b" / "c" / "settings.json"
    monkeypatch.setattr(settings_mod, "CONFIG_PATH", nested)
    save(AppSettings())
    assert nested.exists()


def test_load_corrupt_json_returns_defaults(config_path):
    config_path.write_text("not valid json {{{")
    assert load() == AppSettings()


def test_load_non_object_json_returns_defaults(config_path):
    config_path.write_text("[1, 2, 3]")
    assert load() == AppSettings()


def test_load_partial_object_falls_back_to_defaults_for_missing_fields(config_path):
    config_path.write_text(json.dumps({"destination": "/x"}))
    s = load()
    assert s.destination == "/x"
    assert s.pattern == AppSettings().pattern
    assert s.move_mode is False


def test_load_ignores_unknown_extra_fields(config_path):
    config_path.write_text(json.dumps({
        "destination": "/x",
        "pattern": "{original}",
        "move_mode": True,
        "extra_unknown_field": "ignored",
    }))
    s = load()
    assert s == AppSettings(destination="/x", pattern="{original}", move_mode=True)


def test_atomic_write_leftover_tmp_does_not_clobber_active_config(config_path):
    """Simulate a crash mid-write: load() must read the real file, not .tmp."""
    good = AppSettings(destination="/good", pattern="{original}", move_mode=True)
    save(good)
    original_bytes = config_path.read_bytes()

    # Crash mid-write would leave a partial .tmp behind.
    tmp = config_path.parent / (config_path.name + ".tmp")
    tmp.write_text("partial garbage {")

    assert load() == good
    assert config_path.read_bytes() == original_bytes  # untouched
    assert tmp.exists()  # leftover .tmp not cleaned up here; next save will replace it


def test_successful_save_leaves_no_tmp_behind(config_path):
    save(AppSettings(destination="/v1"))
    tmp = config_path.parent / (config_path.name + ".tmp")
    assert not tmp.exists()
    save(AppSettings(destination="/v2"))
    assert not tmp.exists()
    assert load().destination == "/v2"


def test_overwrite_existing_config(config_path):
    save(AppSettings(destination="/v1", move_mode=False))
    save(AppSettings(destination="/v2", move_mode=True))
    s = load()
    assert s.destination == "/v2"
    assert s.move_mode is True


# ----- stream routes (RAW / Video) -----

def test_stream_routes_default_to_disabled():
    defaults = AppSettings()
    assert defaults.raw == StreamRoute()
    assert defaults.video == StreamRoute()
    assert defaults.raw.enabled is False
    assert defaults.video.enabled is False


def test_stream_routes_roundtrip(config_path):
    original = AppSettings(
        destination="/photos",
        raw=StreamRoute(enabled=True, destination="/archive/raw"),
        video=StreamRoute(enabled=True, destination="/media/video"),
    )
    save(original)
    assert load() == original


def test_load_backward_compat_without_stream_routes(config_path):
    # A settings file that predates this feature must still load, with both
    # streams defaulting to disabled.
    config_path.write_text(json.dumps({
        "destination": "/x",
        "pattern": "{original}",
        "move_mode": True,
    }))
    s = load()
    assert s.raw == StreamRoute()
    assert s.video == StreamRoute()


def test_load_malformed_stream_route_falls_back_to_default(config_path):
    config_path.write_text(json.dumps({
        "destination": "/x",
        "raw": "not-an-object",
        "video": {"enabled": True},  # partial: destination defaults to ""
    }))
    s = load()
    assert s.raw == StreamRoute()
    assert s.video == StreamRoute(enabled=True, destination="")
