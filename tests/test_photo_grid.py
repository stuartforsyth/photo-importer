from __future__ import annotations

from datetime import datetime
from pathlib import Path

import gi
import pytest

gi.require_version("Gtk", "4.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import GdkPixbuf, Gtk  # noqa: E402

from photo_importer.models import PhotoFile, PhotoMetadata
from photo_importer.widgets.photo_grid import PhotoFileItem, PhotoGrid
from photo_importer.widgets.photo_tile import PhotoTile


@pytest.fixture(scope="module", autouse=True)
def _gtk_init():
    if not Gtk.init_check():
        pytest.skip("no display available for GTK widget tests")


def _photo(name: str, *, dt=None, is_video: bool = False) -> PhotoFile:
    return PhotoFile(
        path=Path("/src") / name,
        metadata=PhotoMetadata(capture_dt=dt, camera_model=None),
        is_video=is_video,
    )


def _photos(n: int) -> list[PhotoFile]:
    return [_photo(f"IMG_{i:03d}.JPG", dt=datetime(2024, 1, 1)) for i in range(n)]


# ----- PhotoFileItem wrapper -----

def test_photo_file_item_holds_photo_reference():
    p = _photo("A.JPG")
    item = PhotoFileItem(p)
    assert item.photo is p


# ----- construction -----

def test_grid_construction_succeeds():
    grid = PhotoGrid()
    assert grid is not None


def test_grid_starts_empty():
    grid = PhotoGrid()
    assert grid.selected_photos == []
    assert grid._store.get_n_items() == 0


def test_grid_configures_reflowing_columns():
    # min < max means GridView will reflow as the window resizes.
    grid = PhotoGrid()
    assert grid._gridview.get_min_columns() < grid._gridview.get_max_columns()


# ----- load -----

def test_load_populates_store():
    grid = PhotoGrid()
    photos = _photos(5)
    grid.load(photos)
    assert grid._store.get_n_items() == 5
    assert grid._store.get_item(0).photo is photos[0]
    assert grid._store.get_item(4).photo is photos[4]


def test_load_replaces_previous_photos():
    grid = PhotoGrid()
    grid.load(_photos(3))
    new_photos = _photos(2)
    grid.load(new_photos)
    assert grid._store.get_n_items() == 2
    assert grid._store.get_item(0).photo is new_photos[0]


def test_load_clears_prior_selection():
    grid = PhotoGrid()
    grid.load(_photos(3))
    grid.select_all()
    assert len(grid.selected_photos) == 3
    grid.load(_photos(2))
    assert grid.selected_photos == []


# ----- selection API -----

def test_select_all_selects_all_photos():
    grid = PhotoGrid()
    photos = _photos(4)
    grid.load(photos)
    grid.select_all()
    selected = grid.selected_photos
    assert len(selected) == 4
    assert set(p.path for p in selected) == set(p.path for p in photos)


def test_deselect_all_clears_selection():
    grid = PhotoGrid()
    grid.load(_photos(4))
    grid.select_all()
    grid.deselect_all()
    assert grid.selected_photos == []


def test_select_all_on_empty_grid_is_noop():
    grid = PhotoGrid()
    grid.select_all()
    assert grid.selected_photos == []


def test_selected_photos_preserves_store_order():
    grid = PhotoGrid()
    photos = _photos(5)
    grid.load(photos)
    # Manually select positions 3, 1, 4 in non-sequential order.
    grid._selection.select_item(3, False)
    grid._selection.select_item(1, False)
    grid._selection.select_item(4, False)
    selected = grid.selected_photos
    # Bitset iteration is monotonically increasing → order matches store order.
    assert [p.path.name for p in selected] == [
        "IMG_001.JPG",
        "IMG_003.JPG",
        "IMG_004.JPG",
    ]


# ----- signal -----

def test_selection_changed_signal_emitted_on_select_all():
    grid = PhotoGrid()
    grid.load(_photos(3))
    calls: list[int] = []
    grid.connect("selection-changed", lambda _g: calls.append(1))
    grid.select_all()
    assert sum(calls) >= 1


def test_selection_changed_signal_emitted_on_deselect_all():
    grid = PhotoGrid()
    grid.load(_photos(3))
    grid.select_all()
    calls: list[int] = []
    grid.connect("selection-changed", lambda _g: calls.append(1))
    grid.deselect_all()
    assert sum(calls) >= 1


def test_selection_changed_signal_emitted_on_single_item_toggle():
    grid = PhotoGrid()
    grid.load(_photos(3))
    calls: list[int] = []
    grid.connect("selection-changed", lambda _g: calls.append(1))
    grid._selection.select_item(0, False)
    assert sum(calls) >= 1


# ----- video tiles participate in selection -----

def test_video_files_are_loaded_and_selectable():
    grid = PhotoGrid()
    photos = [
        _photo("IMG.JPG", dt=datetime(2024, 1, 1)),
        _photo("MVI.MP4", is_video=True),
    ]
    grid.load(photos)
    grid.select_all()
    selected = grid.selected_photos
    assert len(selected) == 2
    assert any(p.is_video for p in selected)


# ----- async thumbnail refresh -----

def _make_pixbuf() -> GdkPixbuf.Pixbuf:
    return GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, 4, 4)


def test_refresh_photo_repaints_bound_tile_when_thumbnail_arrives():
    grid = PhotoGrid()
    photo = _photo("A.JPG")
    tile = PhotoTile()
    tile.bind(photo)  # no thumbnail yet -> placeholder
    grid._tiles_by_photo[id(photo)] = tile
    assert tile._image_stack.get_visible_child_name() == "placeholder"

    # An async thumbnail lands; the grid must repaint the on-screen tile.
    photo.thumbnail = _make_pixbuf()
    grid.refresh_photo(photo)
    assert tile._image_stack.get_visible_child_name() == "picture"


def test_refresh_photo_is_noop_for_offscreen_photo():
    grid = PhotoGrid()
    photo = _photo("A.JPG")
    photo.thumbnail = _make_pixbuf()
    grid.refresh_photo(photo)  # not bound to any tile — must not raise
