from __future__ import annotations

from pathlib import Path

import gi
import pytest

gi.require_version("Adw", "1")
gi.require_version("Gtk", "4.0")

from gi.repository import Adw, Gtk  # noqa: E402

from photo_importer.widgets.dest_bar import DestBar
from photo_importer.widgets.source_bar import SourceBar


@pytest.fixture(scope="module", autouse=True)
def _gtk_init():
    if not Gtk.init_check():
        pytest.skip("no display available for GTK widget tests")
    Adw.init()


@pytest.fixture(params=[SourceBar, DestBar])
def bar(request):
    return request.param()


# ----- construction -----

def test_construction_succeeds(bar):
    assert isinstance(bar, Adw.PreferencesGroup)


def test_path_starts_none(bar):
    assert bar.path is None


def test_source_uses_source_titles():
    bar = SourceBar()
    assert "Source" in bar.get_title()
    assert "source" in bar._row.get_title().lower()
    assert "Source" in bar._button.get_label()


def test_dest_uses_destination_titles():
    bar = DestBar()
    assert "Destination" in bar.get_title()
    assert "destination" in bar._row.get_title().lower()
    assert "Destination" in bar._button.get_label()


# ----- programmatic set_path -----

def test_set_path_updates_row_title(bar):
    bar.set_path(Path("/media/ssd/DCIM"))
    assert bar.path == Path("/media/ssd/DCIM")
    assert bar._row.get_title() == "/media/ssd/DCIM"


def test_set_path_none_restores_empty_title(bar):
    bar.set_path(Path("/some/path"))
    empty_title = SourceBar()._row.get_title() if isinstance(bar, SourceBar) else DestBar()._row.get_title()
    bar.set_path(None)
    assert bar.path is None
    assert bar._row.get_title() == empty_title


def test_set_path_does_not_emit_signal(bar):
    fired: list[str] = []
    bar.connect("path-selected", lambda _b, p: fired.append(p))
    bar.set_path(Path("/x"))
    assert fired == []


# ----- chooser flow -----

def test_chooser_done_with_real_folder_emits_and_updates(bar, tmp_path):
    class _Folder:
        def get_path(self):
            return str(tmp_path)

    class _Result:
        pass

    class _Dialog:
        def select_folder_finish(self, _result):
            return _Folder()

    fired: list[str] = []
    bar.connect("path-selected", lambda _b, p: fired.append(p))

    bar._on_chooser_done(_Dialog(), _Result())

    assert bar.path == tmp_path
    assert fired == [str(tmp_path)]


def test_chooser_done_with_user_cancel_is_silent(bar):
    """If the dialog finish raises (Cancel/Escape), state is left untouched."""
    from gi.repository import GLib

    class _DialogRaises:
        def select_folder_finish(self, _result):
            raise GLib.Error("cancelled")

    fired: list[str] = []
    bar.connect("path-selected", lambda _b, p: fired.append(p))
    bar.set_path(Path("/previous"))

    bar._on_chooser_done(_DialogRaises(), object())

    assert bar.path == Path("/previous")
    assert fired == []


def test_button_click_invokes_open_chooser(bar):
    calls: list[int] = []
    bar._open_chooser = lambda: calls.append(1)  # type: ignore[method-assign]
    bar._button.emit("clicked")
    assert calls == [1]


# ----- initial folder (repeat-import convenience) -----

def test_initial_folder_seeds_at_current_path(bar, tmp_path):
    bar.set_path(tmp_path)
    initial = bar._initial_folder()
    assert initial is not None
    assert Path(initial.get_path()) == tmp_path


def test_initial_folder_is_none_when_no_path_set(bar):
    assert bar._initial_folder() is None


def test_initial_folder_is_none_when_remembered_folder_gone(bar, tmp_path):
    bar.set_path(tmp_path / "unmounted-ssd")
    assert bar._initial_folder() is None
