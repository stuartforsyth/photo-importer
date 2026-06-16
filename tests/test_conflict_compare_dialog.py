from __future__ import annotations

from pathlib import Path

import gi
import pytest

gi.require_version("Adw", "1")
gi.require_version("GdkPixbuf", "2.0")
gi.require_version("Gtk", "4.0")

from gi.repository import Adw, GdkPixbuf, GLib, Gtk  # noqa: E402

from photo_importer.models import PhotoFile, PhotoMetadata
from photo_importer.widgets.conflict_compare_dialog import (
    CompareDecision,
    ConflictCompareDialog,
)


@pytest.fixture(scope="module", autouse=True)
def _gtk_init():
    if not Gtk.init_check():
        pytest.skip("no display available for GTK widget tests")
    Adw.init()


def _photo(name: str = "IMG.JPG", *, is_video: bool = False) -> PhotoFile:
    return PhotoFile(
        path=Path("/src") / name,
        metadata=PhotoMetadata(),
        is_video=is_video,
    )


def _solid_pixbuf(width: int = 8, height: int = 8) -> GdkPixbuf.Pixbuf:
    # 3 bytes per pixel (RGB), no alpha.
    pixels = bytes([200, 100, 50] * width * height)
    return GdkPixbuf.Pixbuf.new_from_bytes(
        GLib.Bytes.new(pixels),
        GdkPixbuf.Colorspace.RGB,
        False,
        8,
        width,
        height,
        width * 3,
    )


# ----- title / progress -----

def test_title_reflects_initial_progress():
    dlg = ConflictCompareDialog(total=3)
    dlg.show_pair(_photo("A.JPG"), Path("/dest/A.JPG"), None, current_index=1)
    title = dlg.get_title()
    assert "1 of 3" in title
    assert "A.JPG" in title


def test_title_updates_per_invocation():
    dlg = ConflictCompareDialog(total=3)
    dlg.show_pair(_photo("A.JPG"), Path("/dest/A.JPG"), None, current_index=1)
    dlg.show_pair(_photo("B.JPG"), Path("/dest/B.JPG"), None, current_index=2)
    title = dlg.get_title()
    assert "2 of 3" in title
    assert "B.JPG" in title


# ----- source pane visuals -----

def test_source_video_shows_video_placeholder():
    dlg = ConflictCompareDialog(total=1)
    dlg.show_pair(_photo("MVI.MP4", is_video=True), Path("/dest/MVI.MP4"), None, 1)
    assert dlg.source_pane.current_icon_name == "video-x-generic-symbolic"


def test_source_with_thumbnail_shows_pixbuf():
    dlg = ConflictCompareDialog(total=1)
    photo = _photo("IMG.JPG")
    photo.thumbnail = _solid_pixbuf()
    dlg.show_pair(photo, Path("/dest/IMG.JPG"), None, 1)
    assert dlg.source_pane.current_icon_name is None
    assert dlg.source_pane.current_pixbuf is not None


def test_source_without_thumbnail_uses_image_missing_placeholder():
    dlg = ConflictCompareDialog(total=1)
    dlg.show_pair(_photo("IMG.JPG"), Path("/dest/IMG.JPG"), None, 1)
    assert dlg.source_pane.current_icon_name == "image-missing"


# ----- destination pane visuals -----

def test_dest_with_pixbuf_shows_pixbuf():
    dlg = ConflictCompareDialog(total=1)
    dlg.show_pair(_photo("IMG.JPG"), Path("/dest/IMG.JPG"), _solid_pixbuf(), 1)
    assert dlg.dest_pane.current_pixbuf is not None
    assert dlg.dest_pane.current_icon_name is None


def test_dest_without_pixbuf_uses_image_missing():
    dlg = ConflictCompareDialog(total=1)
    dlg.show_pair(_photo("IMG.JPG"), Path("/dest/IMG.JPG"), None, 1)
    assert dlg.dest_pane.current_icon_name == "image-missing"


def test_dest_mirrors_source_video_placeholder():
    # Destination extension always matches source (FR-22); so a video source
    # implies a video destination and the placeholder follows.
    dlg = ConflictCompareDialog(total=1)
    dlg.show_pair(
        _photo("MVI.MP4", is_video=True),
        Path("/dest/MVI.MP4"),
        _solid_pixbuf(),  # even with a stray pixbuf, video wins
        1,
    )
    assert dlg.dest_pane.current_icon_name == "video-x-generic-symbolic"


# ----- buttons -----

def test_four_action_buttons_present():
    dlg = ConflictCompareDialog(total=1)
    labels = {
        dlg._btn_skip.get_label(),
        dlg._btn_overwrite.get_label(),
        dlg._btn_skip_all.get_label(),
        dlg._btn_overwrite_all.get_label(),
    }
    assert labels == {"Skip", "Overwrite", "Skip All Remaining", "Overwrite All Remaining"}


def test_overwrite_buttons_carry_destructive_class():
    dlg = ConflictCompareDialog(total=1)
    assert "destructive-action" in dlg._btn_overwrite.get_css_classes()
    assert "destructive-action" in dlg._btn_overwrite_all.get_css_classes()
    assert "destructive-action" not in dlg._btn_skip.get_css_classes()
    assert "destructive-action" not in dlg._btn_skip_all.get_css_classes()


@pytest.mark.parametrize(
    "button_attr,expected",
    [
        ("_btn_skip", CompareDecision.SKIP),
        ("_btn_overwrite", CompareDecision.OVERWRITE),
        ("_btn_skip_all", CompareDecision.SKIP_ALL_REMAINING),
        ("_btn_overwrite_all", CompareDecision.OVERWRITE_ALL_REMAINING),
    ],
)
def test_button_click_emits_matching_decision(button_attr, expected):
    dlg = ConflictCompareDialog(total=1)
    fired: list[CompareDecision] = []
    dlg.connect("decision", lambda _d, decision: fired.append(decision))
    getattr(dlg, button_attr).emit("clicked")
    assert fired == [expected]


# ----- cancellation -----

def test_close_request_emits_cancelled_signal():
    dlg = ConflictCompareDialog(total=1)
    fired: list[int] = []
    dlg.connect("cancelled", lambda _d: fired.append(1))
    dlg.emit("close-request")
    assert fired == [1]
