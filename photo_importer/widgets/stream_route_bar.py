from __future__ import annotations

from pathlib import Path
from typing import Optional

import gi

gi.require_version("Adw", "1")
gi.require_version("Gtk", "4.0")

from gi.repository import Adw, Gio, GLib, GObject, Gtk  # noqa: E402

from photo_importer.settings import StreamRoute


class StreamRouteBar(Adw.PreferencesGroup):
    """Optional separate destination folder for one media stream (RAW/Video).

    A single card: an enable switch and — once enabled — a destination row with
    a folder chooser. Files of this stream are relocated to that folder but keep
    the main rename pattern. Emits ``route-changed`` on any user interaction.
    """

    __gtype_name__ = "PhotoImporterStreamRouteBar"

    __gsignals__ = {
        "route-changed": (GObject.SignalFlags.RUN_LAST, None, ()),
    }

    def __init__(self, *, title: str, enable_label: str, dialog_title: str) -> None:
        super().__init__(title=title)

        self._dialog_title = dialog_title
        self._path: Optional[Path] = None
        # While restoring persisted state we suppress route-changed so a
        # programmatic set() doesn't look like a user edit.
        self._loading = False

        self._enable_row = Adw.ActionRow(title=enable_label)
        self._enable_switch = Gtk.Switch(valign=Gtk.Align.CENTER)
        self._enable_switch.connect("notify::active", self._on_enable_toggled)
        self._enable_row.add_suffix(self._enable_switch)
        self._enable_row.set_activatable_widget(self._enable_switch)
        self.add(self._enable_row)

        self._dest_row = Adw.ActionRow(title="No folder selected")
        self._dest_row.add_css_class("property")
        self._choose_btn = Gtk.Button(label="Choose Folder…", valign=Gtk.Align.CENTER)
        self._choose_btn.connect("clicked", lambda _b: self._open_chooser())
        self._dest_row.add_suffix(self._choose_btn)
        self._dest_row.set_visible(False)
        self.add(self._dest_row)

    # ----- public API -----

    @property
    def enabled(self) -> bool:
        return self._enable_switch.get_active()

    def to_route(self) -> StreamRoute:
        return StreamRoute(
            enabled=self._enable_switch.get_active(),
            destination=str(self._path) if self._path is not None else "",
        )

    def set_state(self, route: StreamRoute) -> None:
        self._loading = True
        try:
            self._enable_switch.set_active(route.enabled)
            if route.destination:
                self._set_path(Path(route.destination))
            self._dest_row.set_visible(route.enabled)
        finally:
            self._loading = False

    def is_valid(self) -> bool:
        """An enabled stream needs a destination; a disabled one is always OK."""
        if not self._enable_switch.get_active():
            return True
        return self._path is not None

    # ----- internals -----

    def _set_path(self, path: Optional[Path]) -> None:
        self._path = path
        self._dest_row.set_title(str(path) if path is not None else "No folder selected")

    def _on_enable_toggled(self, *_args) -> None:
        self._dest_row.set_visible(self._enable_switch.get_active())
        if self._loading:
            return
        self.emit("route-changed")

    def _open_chooser(self) -> None:
        dialog = Gtk.FileDialog.new()
        dialog.set_title(self._dialog_title)
        if self._path is not None and self._path.is_dir():
            dialog.set_initial_folder(Gio.File.new_for_path(str(self._path)))
        dialog.select_folder(self._parent_window(), None, self._on_chooser_done)

    def _on_chooser_done(self, dialog: Gtk.FileDialog, result: Gio.AsyncResult) -> None:
        try:
            folder = dialog.select_folder_finish(result)
        except GLib.Error:
            return
        if folder is None:
            return
        self._set_path(Path(folder.get_path()))
        self.emit("route-changed")

    def _parent_window(self) -> Optional[Gtk.Window]:
        root = self.get_root()
        return root if isinstance(root, Gtk.Window) else None
