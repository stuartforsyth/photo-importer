from __future__ import annotations

from pathlib import Path

import gi
import pytest

gi.require_version("Gtk", "4.0")

from gi.repository import Gtk  # noqa: E402

from photo_importer import app as app_mod

STYLE_PATH = Path(app_mod.__file__).parent / "style.css"


@pytest.fixture(scope="module", autouse=True)
def _gtk_init():
    if not Gtk.init_check():
        pytest.skip("no display available for GTK CSS tests")


def test_style_css_ships_with_package():
    assert STYLE_PATH.exists(), f"missing stylesheet at {STYLE_PATH}"


def test_style_css_parses_cleanly():
    parse_errors: list[str] = []
    provider = Gtk.CssProvider()
    provider.connect(
        "parsing-error",
        lambda _p, _section, err: parse_errors.append(err.message),
    )
    provider.load_from_path(str(STYLE_PATH))
    assert parse_errors == []


def test_style_css_targets_photo_tile_selection():
    text = STYLE_PATH.read_text()
    assert ".photo-tile.selected" in text
    assert ".tile-caption" in text
    assert "linear-gradient" in text


def test_app_module_points_at_style_css():
    assert app_mod._STYLE_PATH == STYLE_PATH
