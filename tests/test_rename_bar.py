from __future__ import annotations

from datetime import datetime
from pathlib import Path

import gi
import pytest

gi.require_version("Adw", "1")
gi.require_version("Gtk", "4.0")

from gi.repository import Adw, Gtk  # noqa: E402

from photo_importer.models import PhotoFile, PhotoMetadata
from photo_importer.widgets.rename_bar import RenameBar


@pytest.fixture(scope="module", autouse=True)
def _gtk_init():
    if not Gtk.init_check():
        pytest.skip("no display available for GTK widget tests")
    Adw.init()


def _photo(
    name: str = "IMG_1234.JPG",
    *,
    capture_dt: datetime | None = None,
    camera: str | None = None,
    is_video: bool = False,
) -> PhotoFile:
    return PhotoFile(
        path=Path("/src") / name,
        metadata=PhotoMetadata(capture_dt=capture_dt, camera_model=camera),
        is_video=is_video,
    )


# ----- construction -----

def test_construction_succeeds():
    bar = RenameBar()
    assert isinstance(bar, Adw.PreferencesGroup)
    assert bar.pattern == ""


# ----- pattern setter -----

def test_set_pattern_updates_entry_text():
    bar = RenameBar()
    bar.set_pattern("{year}/{original}")
    assert bar.pattern == "{year}/{original}"


# ----- pattern-changed signal -----

def test_pattern_changed_emitted_when_entry_changes():
    bar = RenameBar()
    fired: list[str] = []
    bar.connect("pattern-changed", lambda _b, p: fired.append(p))
    # Drive the buffer to simulate user typing one char at a time, which
    # fires exactly one "changed" per insertion (set_text fires twice —
    # clear, then set — so it isn't a clean per-keystroke model).
    buf = bar._entry.get_buffer()
    buf.insert_text(0, "a", -1)
    buf.insert_text(1, "b", -1)
    buf.insert_text(2, "c", -1)
    assert fired == ["a", "ab", "abc"]


# ----- live preview -----

def test_preview_uses_sample_metadata():
    bar = RenameBar()
    bar.set_sample(_photo(
        "IMG_1234.JPG",
        capture_dt=datetime(2024, 5, 31, 14, 30, 22),
        camera="Canon EOS R5",
    ))
    bar.set_pattern("{year}/{year}-{month}-{day}/{original}")
    assert bar._preview.get_text() == "2024/2024-05-31/IMG_1234.JPG"


def test_preview_shows_unknown_for_missing_metadata():
    bar = RenameBar()
    bar.set_sample(_photo("IMG.JPG"))
    bar.set_pattern("{year}-{month}-{day}_{camera}")
    assert "unknown" in bar._preview.get_text()


def test_preview_appends_original_extension():
    bar = RenameBar()
    bar.set_sample(_photo("RAW_FILE.CR2"))
    bar.set_pattern("{original}")
    assert bar._preview.get_text().endswith(".CR2")


def test_preview_for_video_resolves_date_tokens_to_unknown():
    bar = RenameBar()
    bar.set_sample(_photo("MVI.MP4", is_video=True))
    bar.set_pattern("{year}/{original}")
    assert bar._preview.get_text() == "unknown/MVI.MP4"


def test_preview_updates_when_sample_changes():
    bar = RenameBar()
    bar.set_pattern("{original}")
    bar.set_sample(_photo("A.JPG"))
    first = bar._preview.get_text()
    bar.set_sample(_photo("B.JPG"))
    second = bar._preview.get_text()
    assert first != second
    assert second.endswith("B.JPG")


def test_preview_empty_when_no_pattern():
    bar = RenameBar()
    bar.set_sample(_photo("IMG.JPG"))
    bar.set_pattern("")
    # Empty preview placeholder, not the sample filename.
    assert "IMG.JPG" not in bar._preview.get_text()


def test_preview_empty_when_no_sample():
    bar = RenameBar()
    bar.set_pattern("{year}/{original}")
    assert "IMG" not in bar._preview.get_text()
    assert "unknown" not in bar._preview.get_text()


# ----- invalid pattern handling -----

def test_invalid_pattern_adds_error_css_class():
    bar = RenameBar()
    bar.set_sample(_photo("IMG.JPG"))
    bar.set_pattern("{bogus}/{original}")
    assert "error" in bar._entry.get_css_classes()


def test_valid_pattern_clears_error_css_class():
    bar = RenameBar()
    bar.set_sample(_photo("IMG.JPG"))
    bar.set_pattern("{bogus}")
    assert "error" in bar._entry.get_css_classes()
    bar.set_pattern("{original}")
    assert "error" not in bar._entry.get_css_classes()


def test_invalid_pattern_does_not_call_expand():
    bar = RenameBar()
    bar.set_sample(_photo("IMG.JPG"))
    # Bogus pattern would still expand without raising (renamer leaves unknown
    # tokens literal), but the bar should show the explicit "Invalid pattern"
    # message instead so the user sees the validation failure.
    bar.set_pattern("{bogus}")
    assert "{bogus}" not in bar._preview.get_text()
    assert "Invalid" in bar._preview.get_text()
