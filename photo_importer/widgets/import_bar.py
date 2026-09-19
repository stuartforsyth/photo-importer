from __future__ import annotations

import gi

gi.require_version("Adw", "1")
gi.require_version("Gtk", "4.0")

from gi.repository import Adw, GObject, Gtk  # noqa: E402

from photo_importer.core.importer import ProgressEvent

_STACK_MODE = "mode"
_STACK_PROGRESS = "progress"


class ImportBar(Adw.PreferencesGroup):
    """Bottom action bar: Copy/Move toggle, Import button, progress view."""

    __gtype_name__ = "PhotoImporterImportBar"

    __gsignals__ = {
        "import-requested": (GObject.SignalFlags.RUN_LAST, None, ()),
        "move-mode-changed": (GObject.SignalFlags.RUN_LAST, None, (bool,)),
    }

    def __init__(self) -> None:
        super().__init__(title="Import")

        self._selection_count = 0
        self._destination_set = False
        self._pattern_set = False
        self._streams_ready = True
        self._details_ready = True
        self._importing = False

        # Mode page: linked Copy / Move toggle pair.
        self._mode_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        self._mode_box.add_css_class("linked")
        self._copy_btn = Gtk.ToggleButton(label="Copy", active=True)
        self._move_btn = Gtk.ToggleButton(label="Move")
        self._move_btn.set_group(self._copy_btn)
        self._mode_box.append(self._copy_btn)
        self._mode_box.append(self._move_btn)
        # Connecting only to Move avoids emitting twice for a single toggle —
        # active=True means Move; active=False means the user picked Copy.
        self._move_btn.connect(
            "toggled",
            lambda b: self.emit("move-mode-changed", b.get_active()),
        )

        # Progress page: bar above filename label.
        self._progress_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        self._progress_bar = Gtk.ProgressBar(show_text=True)
        self._progress_label = Gtk.Label(xalign=0.0)
        self._progress_label.add_css_class("dim-label")
        self._progress_label.add_css_class("caption")
        self._progress_box.append(self._progress_bar)
        self._progress_box.append(self._progress_label)

        self._stack = Gtk.Stack()
        self._stack.add_named(self._mode_box, _STACK_MODE)
        self._stack.add_named(self._progress_box, _STACK_PROGRESS)
        self._stack.set_visible_child_name(_STACK_MODE)

        self._row = Adw.ActionRow()
        self._row.add_prefix(self._stack)

        self._import_btn = Gtk.Button(valign=Gtk.Align.CENTER)
        self._import_btn.add_css_class("suggested-action")
        self._import_btn.connect(
            "clicked", lambda _b: self.emit("import-requested")
        )
        self._row.add_suffix(self._import_btn)

        self.add(self._row)
        self._refresh_button()

    # ----- selection / config inputs -----

    def set_selection_count(self, count: int) -> None:
        self._selection_count = max(0, int(count))
        self._refresh_button()

    def set_destination_set(self, has_destination: bool) -> None:
        self._destination_set = bool(has_destination)
        self._refresh_button()

    def set_pattern_set(self, has_pattern: bool) -> None:
        self._pattern_set = bool(has_pattern)
        self._refresh_button()

    def set_streams_ready(self, ready: bool) -> None:
        """Gate on per-stream (RAW/Video) route validity — an enabled stream
        that lacks a destination or has an invalid pattern blocks import."""
        self._streams_ready = bool(ready)
        self._refresh_button()

    def set_details_ready(self, ready: bool) -> None:
        """Gate on file details (EXIF) having finished loading in the
        background — the rename pattern needs them to build correct paths."""
        self._details_ready = bool(ready)
        self._refresh_button()

    @property
    def move_mode(self) -> bool:
        return self._move_btn.get_active()

    def set_move_mode(self, value: bool) -> None:
        if value:
            self._move_btn.set_active(True)
        else:
            self._copy_btn.set_active(True)

    # ----- progress lifecycle -----

    def start_progress(self, total: int) -> None:
        self._importing = True
        self._progress_bar.set_fraction(0.0)
        self._progress_bar.set_text(f"0 / {total}")
        self._progress_label.set_text("")
        self._stack.set_visible_child_name(_STACK_PROGRESS)
        self._refresh_button()

    def update_progress(self, event: ProgressEvent) -> None:
        fraction = (event.current / event.total) if event.total else 0.0
        self._progress_bar.set_fraction(fraction)
        self._progress_bar.set_text(f"{event.current} / {event.total}")
        verb = "Moving" if self.move_mode else "Copying"
        self._progress_label.set_text(f"{verb}: {event.current_file}")

    def end_progress(self) -> None:
        self._importing = False
        self._stack.set_visible_child_name(_STACK_MODE)
        self._refresh_button()

    # ----- internals -----

    def _refresh_button(self) -> None:
        n = self._selection_count
        label = "Import 1 File" if n == 1 else f"Import {n} Files"
        self._import_btn.set_label(label)
        ready = (
            n > 0
            and self._destination_set
            and self._pattern_set
            and self._streams_ready
            and self._details_ready
            and not self._importing
        )
        self._import_btn.set_sensitive(ready)
