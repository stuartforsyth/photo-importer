from __future__ import annotations

from pathlib import Path
from typing import Optional

import gi

gi.require_version("Adw", "1")
gi.require_version("Gtk", "4.0")

from gi.repository import Adw, Gio, GLib, GObject, Gtk  # noqa: E402


class FolderPickerBar(Adw.PreferencesGroup):
    """Internal base for SourceBar / DestBar.

    A PreferencesGroup containing one ActionRow whose title is the currently
    selected folder path, with a suffix button that opens a folder picker.
    Emits ``path-selected`` only on user choice — never on programmatic set.
    """

    __gsignals__ = {
        "path-selected": (GObject.SignalFlags.RUN_LAST, None, (str,)),
    }

    def __init__(
        self,
        *,
        group_title: str,
        button_label: str,
        empty_title: str,
        dialog_title: str,
    ) -> None:
        super().__init__(title=group_title)

        self._empty_title = empty_title
        self._dialog_title = dialog_title
        self._path: Optional[Path] = None

        self._row = Adw.ActionRow(title=empty_title)
        self._button = Gtk.Button(label=button_label, valign=Gtk.Align.CENTER)
        self._button.connect("clicked", lambda _b: self._open_chooser())
        self._row.add_suffix(self._button)
        self.add(self._row)

    @property
    def path(self) -> Optional[Path]:
        return self._path

    def set_path(self, path: Optional[Path]) -> None:
        self._path = path
        self._row.set_title(str(path) if path is not None else self._empty_title)

    def _open_chooser(self) -> None:
        dialog = Gtk.FileDialog.new()
        dialog.set_title(self._dialog_title)
        initial = self._initial_folder()
        if initial is not None:
            dialog.set_initial_folder(initial)
        dialog.select_folder(self._parent_window(), None, self._on_chooser_done)

    def _initial_folder(self) -> Optional[Gio.File]:
        """Seed the picker at the current folder so repeat imports to the same
        destination open there by default. Returns None (picker uses its own
        default) when no folder is set or the remembered one no longer exists.
        """
        if self._path is not None and self._path.is_dir():
            return Gio.File.new_for_path(str(self._path))
        return None

    def _on_chooser_done(self, dialog: Gtk.FileDialog, result: Gio.AsyncResult) -> None:
        try:
            folder = dialog.select_folder_finish(result)
        except GLib.Error:
            return
        if folder is None:
            return
        path = Path(folder.get_path())
        self.set_path(path)
        self.emit("path-selected", str(path))

    def _parent_window(self) -> Optional[Gtk.Window]:
        root = self.get_root()
        return root if isinstance(root, Gtk.Window) else None
