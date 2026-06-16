from __future__ import annotations

from typing import Optional

import gi

gi.require_version("Adw", "1")
gi.require_version("Gtk", "4.0")

from gi.repository import Adw, GObject, Gtk  # noqa: E402

from photo_importer.core import renamer
from photo_importer.models import PhotoFile

_NO_PREVIEW = "—"
_INVALID_PREVIEW = "Invalid pattern"
_ERROR_CSS_CLASS = "error"
_PREVIEW_SEQUENCE = 1


class RenameBar(Adw.PreferencesGroup):
    __gtype_name__ = "PhotoImporterRenameBar"

    __gsignals__ = {
        "pattern-changed": (GObject.SignalFlags.RUN_LAST, None, (str,)),
    }

    def __init__(self) -> None:
        super().__init__(title="Rename Pattern")

        self._sample: Optional[PhotoFile] = None

        self._row = Adw.ActionRow()
        self._entry = Gtk.Entry(hexpand=True, valign=Gtk.Align.CENTER)
        self._entry.set_placeholder_text("{year}/{year}-{month}-{day}/{original}")
        self._entry.connect("changed", self._on_entry_changed)

        self._preview = Gtk.Label(label=_NO_PREVIEW, xalign=0.0, valign=Gtk.Align.CENTER)
        self._preview.add_css_class("dim-label")
        self._preview.add_css_class("caption")

        self._row.add_prefix(self._entry)
        self._row.add_suffix(self._preview)
        self.add(self._row)

    # ----- public API -----

    @property
    def pattern(self) -> str:
        return self._entry.get_text()

    def set_pattern(self, pattern: str) -> None:
        # Setting the entry text fires "changed", which refreshes preview + error state.
        self._entry.set_text(pattern)

    def set_sample(self, photo: Optional[PhotoFile]) -> None:
        self._sample = photo
        self._refresh_preview()

    # ----- internals -----

    def _on_entry_changed(self, _entry: Gtk.Entry) -> None:
        self._refresh_preview()
        self.emit("pattern-changed", self._entry.get_text())

    def _refresh_preview(self) -> None:
        pattern = self._entry.get_text()
        errors = renamer.validate_pattern(pattern)
        if errors:
            self._entry.add_css_class(_ERROR_CSS_CLASS)
        else:
            self._entry.remove_css_class(_ERROR_CSS_CLASS)
        self._preview.set_text(self._compute_preview(pattern, errors))

    def _compute_preview(self, pattern: str, errors: list[str]) -> str:
        if not pattern:
            return _NO_PREVIEW
        if errors:
            return _INVALID_PREVIEW
        if self._sample is None:
            return _NO_PREVIEW
        relative = renamer.expand(pattern, self._sample, _PREVIEW_SEQUENCE)
        return f"{relative}{self._sample.path.suffix}"
