from __future__ import annotations

import gi
import pytest

gi.require_version("Adw", "1")
gi.require_version("Gtk", "4.0")

from gi.repository import Adw, Gtk  # noqa: E402

from photo_importer.core.importer import ProgressEvent
from photo_importer.widgets.import_bar import ImportBar


@pytest.fixture(scope="module", autouse=True)
def _gtk_init():
    if not Gtk.init_check():
        pytest.skip("no display available for GTK widget tests")
    Adw.init()


def _ready_bar(*, selection: int = 1) -> ImportBar:
    bar = ImportBar()
    bar.set_destination_set(True)
    bar.set_pattern_set(True)
    bar.set_selection_count(selection)
    return bar


# ----- construction -----

def test_construction_succeeds():
    bar = ImportBar()
    assert isinstance(bar, Adw.PreferencesGroup)


def test_initially_in_mode_view():
    bar = ImportBar()
    assert bar._stack.get_visible_child_name() == "mode"


def test_initially_copy_mode():
    bar = ImportBar()
    assert bar.move_mode is False


# ----- button label -----

def test_button_label_with_zero_files():
    bar = ImportBar()
    assert bar._import_btn.get_label() == "Import 0 Files"


def test_button_label_with_one_file():
    bar = ImportBar()
    bar.set_selection_count(1)
    assert bar._import_btn.get_label() == "Import 1 File"


def test_button_label_with_many_files():
    bar = ImportBar()
    bar.set_selection_count(42)
    assert bar._import_btn.get_label() == "Import 42 Files"


# ----- button sensitivity -----

def test_button_disabled_initially():
    bar = ImportBar()
    assert not bar._import_btn.get_sensitive()


def test_button_enabled_when_all_conditions_met():
    bar = _ready_bar()
    assert bar._import_btn.get_sensitive()


def test_button_disabled_when_no_selection():
    bar = _ready_bar()
    bar.set_selection_count(0)
    assert not bar._import_btn.get_sensitive()


def test_button_disabled_when_no_destination():
    bar = _ready_bar()
    bar.set_destination_set(False)
    assert not bar._import_btn.get_sensitive()


def test_button_disabled_when_no_pattern():
    bar = _ready_bar()
    bar.set_pattern_set(False)
    assert not bar._import_btn.get_sensitive()


def test_button_disabled_during_progress():
    bar = _ready_bar()
    assert bar._import_btn.get_sensitive()
    bar.start_progress(total=10)
    assert not bar._import_btn.get_sensitive()


def test_button_re_enabled_after_end_progress():
    bar = _ready_bar()
    bar.start_progress(total=10)
    bar.end_progress()
    assert bar._import_btn.get_sensitive()


# ----- import-requested signal -----

def test_clicking_import_emits_signal():
    bar = _ready_bar()
    fired: list[int] = []
    bar.connect("import-requested", lambda _b: fired.append(1))
    bar._import_btn.emit("clicked")
    assert fired == [1]


# ----- move-mode -----

def test_set_move_mode_true_updates_state():
    bar = ImportBar()
    bar.set_move_mode(True)
    assert bar.move_mode is True


def test_set_move_mode_false_restores_copy():
    bar = ImportBar()
    bar.set_move_mode(True)
    bar.set_move_mode(False)
    assert bar.move_mode is False


def test_move_mode_changed_signal_fires_on_toggle():
    bar = ImportBar()
    fired: list[bool] = []
    bar.connect("move-mode-changed", lambda _b, val: fired.append(val))
    bar.set_move_mode(True)
    bar.set_move_mode(False)
    assert fired == [True, False]


# ----- progress lifecycle -----

def test_start_progress_switches_to_progress_view():
    bar = _ready_bar()
    bar.start_progress(total=12)
    assert bar._stack.get_visible_child_name() == "progress"


def test_start_progress_resets_bar():
    bar = _ready_bar()
    bar.start_progress(total=12)
    assert bar._progress_bar.get_fraction() == 0.0
    assert bar._progress_bar.get_text() == "0 / 12"
    assert bar._progress_label.get_text() == ""


def test_update_progress_updates_bar_and_text():
    bar = _ready_bar()
    bar.start_progress(total=12)
    bar.update_progress(ProgressEvent(current=3, total=12, current_file="IMG_0042.CR2"))
    assert bar._progress_bar.get_fraction() == pytest.approx(3 / 12)
    assert bar._progress_bar.get_text() == "3 / 12"
    assert "IMG_0042.CR2" in bar._progress_label.get_text()


def test_update_progress_label_uses_copying_in_copy_mode():
    bar = _ready_bar()
    bar.set_move_mode(False)
    bar.start_progress(total=10)
    bar.update_progress(ProgressEvent(current=1, total=10, current_file="A.JPG"))
    assert bar._progress_label.get_text().startswith("Copying")


def test_update_progress_label_uses_moving_in_move_mode():
    bar = _ready_bar()
    bar.set_move_mode(True)
    bar.start_progress(total=10)
    bar.update_progress(ProgressEvent(current=1, total=10, current_file="A.JPG"))
    assert bar._progress_label.get_text().startswith("Moving")


def test_end_progress_returns_to_mode_view():
    bar = _ready_bar()
    bar.start_progress(total=10)
    bar.end_progress()
    assert bar._stack.get_visible_child_name() == "mode"
