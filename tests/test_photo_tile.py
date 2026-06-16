from __future__ import annotations

from datetime import datetime
from pathlib import Path

import gi
import pytest

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk  # noqa: E402

from photo_importer.models import PhotoFile, PhotoMetadata
from photo_importer.widgets.photo_tile import (
    TILE_SIZE,
    PhotoTile,
    _caption_for,
)


@pytest.fixture(scope="module", autouse=True)
def _gtk_init():
    if not Gtk.init_check():
        pytest.skip("no display available for GTK widget tests")


def _photo(name="IMG_0001.CR2", *, dt=None, camera=None, is_video=False, thumb=None):
    return PhotoFile(
        path=Path("/src") / name,
        metadata=PhotoMetadata(capture_dt=dt, camera_model=camera),
        is_video=is_video,
        thumbnail=thumb,
    )


# ----- caption helper -----

def test_caption_photo_with_date():
    photo = _photo(dt=datetime(2024, 5, 31, 14, 30, 22))
    assert _caption_for(photo) == "2024-05-31"


def test_caption_photo_without_date_says_no_date():
    assert _caption_for(_photo(dt=None)) == "No date"


def test_caption_video_says_video_regardless_of_date():
    photo = _photo(dt=datetime(2024, 5, 31), is_video=True)
    assert _caption_for(photo) == "Video"


# ----- tile state -----

def test_tile_construction_sets_size_request():
    tile = PhotoTile()
    w, h = tile.get_size_request()
    assert (w, h) == (TILE_SIZE, TILE_SIZE)


def test_tile_has_photo_tile_css_class():
    tile = PhotoTile()
    assert tile.has_css_class("photo-tile")


def test_bind_photo_sets_filename_and_date_caption():
    tile = PhotoTile()
    tile.bind(_photo("IMG_0042.CR2", dt=datetime(2024, 5, 31)))
    assert tile._filename_label.get_text() == "IMG_0042.CR2"
    assert tile._date_label.get_text() == "2024-05-31"


def test_bind_photo_without_thumbnail_shows_image_missing_placeholder():
    tile = PhotoTile()
    tile.bind(_photo("IMG.JPG"))  # no thumbnail, not a video
    assert tile._image_stack.get_visible_child_name() == "placeholder"
    assert tile._placeholder.get_icon_name() == "image-missing"


def test_bind_video_shows_video_placeholder_icon_and_video_caption():
    tile = PhotoTile()
    tile.bind(_photo("MVI_0001.MP4", is_video=True))
    assert tile._image_stack.get_visible_child_name() == "placeholder"
    assert tile._placeholder.get_icon_name() == "video-x-generic-symbolic"
    assert tile._date_label.get_text() == "Video"


def test_bind_photo_with_no_date_shows_no_date_caption():
    tile = PhotoTile()
    tile.bind(_photo("IMG.JPG", dt=None))
    assert tile._date_label.get_text() == "No date"


def test_video_tile_ignores_thumbnail_field():
    # Even if some upstream code accidentally sets a thumbnail on a video PhotoFile,
    # the tile must still show the video placeholder.
    fake_pixbuf = object()  # sentinel: never accessed if is_video skips the picture branch
    tile = PhotoTile()
    tile.bind(_photo("MVI.MP4", is_video=True, thumb=fake_pixbuf))
    assert tile._image_stack.get_visible_child_name() == "placeholder"
    assert tile._placeholder.get_icon_name() == "video-x-generic-symbolic"


# ----- selection -----

def test_selected_defaults_to_false():
    tile = PhotoTile()
    assert tile.selected is False


def test_selected_setter_updates_checkbox():
    tile = PhotoTile()
    tile.selected = True
    assert tile.selected is True
    assert tile._checkbox.get_active() is True
    tile.selected = False
    assert tile.selected is False
    assert tile._checkbox.get_active() is False


def test_connect_toggled_fires_on_selection_change():
    tile = PhotoTile()
    calls: list[bool] = []
    tile.connect_toggled(lambda btn: calls.append(btn.get_active()))
    tile.selected = True
    tile.selected = False
    assert calls == [True, False]


# ----- click-anywhere-to-toggle -----

def test_click_toggles_selection():
    tile = PhotoTile()
    assert tile.selected is False
    tile._on_clicked(None, 1, 0.0, 0.0)
    assert tile.selected is True
    tile._on_clicked(None, 1, 0.0, 0.0)
    assert tile.selected is False


def test_checkbox_is_visually_present_but_not_interactive():
    # set_can_target(False) means the overlay-level gesture handles all clicks;
    # the checkbox cannot intercept them on its own.
    tile = PhotoTile()
    assert tile._checkbox.get_can_target() is False


# ----- rebinding -----

def test_rebind_updates_caption_and_picture_state():
    tile = PhotoTile()
    tile.bind(_photo("A.JPG", dt=datetime(2024, 1, 1)))
    assert tile._filename_label.get_text() == "A.JPG"
    assert tile._image_stack.get_visible_child_name() == "placeholder"
    assert tile._placeholder.get_icon_name() == "image-missing"

    tile.bind(_photo("B.MP4", is_video=True))
    assert tile._filename_label.get_text() == "B.MP4"
    assert tile._date_label.get_text() == "Video"
    assert tile._placeholder.get_icon_name() == "video-x-generic-symbolic"


# ----- selected CSS class -----

def test_tile_has_no_selected_class_initially():
    tile = PhotoTile()
    assert "selected" not in tile.get_css_classes()


def test_selecting_tile_adds_selected_css_class():
    tile = PhotoTile()
    tile.selected = True
    assert "selected" in tile.get_css_classes()


def test_deselecting_tile_removes_selected_css_class():
    tile = PhotoTile()
    tile.selected = True
    tile.selected = False
    assert "selected" not in tile.get_css_classes()


def test_click_toggles_selected_css_class():
    tile = PhotoTile()
    # Simulate the overlay click — it should flip the checkbox AND the class.
    tile._on_clicked(None, 1, 0, 0)
    assert "selected" in tile.get_css_classes()
    tile._on_clicked(None, 1, 0, 0)
    assert "selected" not in tile.get_css_classes()
