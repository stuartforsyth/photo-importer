from __future__ import annotations

from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Optional

import gi

gi.require_version("Adw", "1")
gi.require_version("GdkPixbuf", "2.0")
gi.require_version("Gtk", "4.0")

from gi.repository import Adw, GdkPixbuf, GObject, Gtk  # noqa: E402

import humanize  # noqa: E402

from photo_importer.models import PhotoFile

_VIDEO_ICON = "video-x-generic-symbolic"
_MISSING_ICON = "image-missing"
_ICON_PIXEL_SIZE = 96
_PANE_SIZE = 200
_DT_FORMAT = "%Y-%m-%d %H:%M"
_MISSING = "—"


class CompareDecision(Enum):
    SKIP = "skip"
    OVERWRITE = "overwrite"
    SKIP_ALL_REMAINING = "skip_all_remaining"
    OVERWRITE_ALL_REMAINING = "overwrite_all_remaining"


class ConflictCompareDialog(Adw.Window):
    """Per-file comparison dialog (FR-51, FR-52).

    Construct once with the total conflict count, then call
    :meth:`show_pair` for each conflict in turn — title progress updates
    in place so the dialog can be reused.
    """

    __gtype_name__ = "PhotoImporterConflictCompareDialog"

    __gsignals__ = {
        # Fired when the user clicks one of the four action buttons.
        "decision": (GObject.SignalFlags.RUN_LAST, None, (object,)),
        # Fired on Esc / window-close. Treated as cancel by the state machine.
        "cancelled": (GObject.SignalFlags.RUN_LAST, None, ()),
    }

    def __init__(
        self,
        total: int,
        *,
        parent: Optional[Gtk.Window] = None,
    ) -> None:
        super().__init__(transient_for=parent, modal=True)
        self.set_default_size(560, 480)
        self._total = total

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        root.set_margin_top(12)
        root.set_margin_bottom(12)
        root.set_margin_start(12)
        root.set_margin_end(12)
        self.set_content(root)

        panes = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL, spacing=24, homogeneous=True
        )
        self._source_pane = _ComparePane("SOURCE")
        self._dest_pane = _ComparePane("DESTINATION")
        panes.append(self._source_pane)
        panes.append(self._dest_pane)
        root.append(panes)

        row1 = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12, homogeneous=True)
        self._btn_skip = Gtk.Button(label="Skip")
        self._btn_overwrite = Gtk.Button(label="Overwrite")
        self._btn_overwrite.add_css_class("destructive-action")
        row1.append(self._btn_skip)
        row1.append(self._btn_overwrite)
        root.append(row1)

        row2 = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12, homogeneous=True)
        self._btn_skip_all = Gtk.Button(label="Skip All Remaining")
        self._btn_overwrite_all = Gtk.Button(label="Overwrite All Remaining")
        self._btn_overwrite_all.add_css_class("destructive-action")
        row2.append(self._btn_skip_all)
        row2.append(self._btn_overwrite_all)
        root.append(row2)

        self._btn_skip.connect(
            "clicked", lambda _b: self._emit_decision(CompareDecision.SKIP)
        )
        self._btn_overwrite.connect(
            "clicked", lambda _b: self._emit_decision(CompareDecision.OVERWRITE)
        )
        self._btn_skip_all.connect(
            "clicked",
            lambda _b: self._emit_decision(CompareDecision.SKIP_ALL_REMAINING),
        )
        self._btn_overwrite_all.connect(
            "clicked",
            lambda _b: self._emit_decision(CompareDecision.OVERWRITE_ALL_REMAINING),
        )

        self.connect("close-request", self._on_close_request)

    def show_pair(
        self,
        source: PhotoFile,
        dest: Path,
        dest_thumb: Optional[GdkPixbuf.Pixbuf],
        current_index: int,
    ) -> None:
        self.set_title(
            f"File Exists: {source.path.name} — {current_index} of {self._total}"
        )
        self._source_pane.populate_from_photo(source)
        # The destination extension always mirrors the source's (FR-22), so a
        # video source implies a video destination.
        self._dest_pane.populate_from_path(
            dest, dest_thumb, is_video=source.is_video
        )

    @property
    def source_pane(self) -> "_ComparePane":
        return self._source_pane

    @property
    def dest_pane(self) -> "_ComparePane":
        return self._dest_pane

    def _emit_decision(self, decision: CompareDecision) -> None:
        self.emit("decision", decision)

    def _on_close_request(self, _window: Gtk.Window) -> bool:
        self.emit("cancelled")
        return False  # let the default close handler run


class _ComparePane(Gtk.Box):
    def __init__(self, heading: str) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        heading_label = Gtk.Label(label=heading, xalign=0.0)
        heading_label.add_css_class("heading")
        self.append(heading_label)

        self._stack = Gtk.Stack()
        self._picture = Gtk.Picture()
        self._picture.set_can_shrink(True)
        self._picture.set_content_fit(Gtk.ContentFit.CONTAIN)
        self._picture.set_size_request(_PANE_SIZE, _PANE_SIZE)
        self._stack.add_named(self._picture, "picture")

        self._icon = Gtk.Image()
        self._icon.set_pixel_size(_ICON_PIXEL_SIZE)
        self._icon.set_size_request(_PANE_SIZE, _PANE_SIZE)
        self._icon.add_css_class("dim-label")
        self._stack.add_named(self._icon, "icon")
        self.append(self._stack)

        self._current_pixbuf: Optional[GdkPixbuf.Pixbuf] = None

        self._size_label = Gtk.Label(xalign=0.0)
        self._date_label = Gtk.Label(xalign=0.0)
        self._path_label = Gtk.Label(xalign=0.0, wrap=True, selectable=True)
        self._path_label.set_max_width_chars(40)
        self.append(self._size_label)
        self.append(self._date_label)
        self.append(self._path_label)

    def populate_from_photo(self, photo: PhotoFile) -> None:
        if photo.is_video:
            self._show_icon(_VIDEO_ICON)
        elif photo.thumbnail is not None:
            self._show_pixbuf(photo.thumbnail)
        else:
            self._show_icon(_MISSING_ICON)
        self._populate_facts(photo.path)

    def populate_from_path(
        self,
        path: Path,
        pixbuf: Optional[GdkPixbuf.Pixbuf],
        *,
        is_video: bool,
    ) -> None:
        if is_video:
            self._show_icon(_VIDEO_ICON)
        elif pixbuf is not None:
            self._show_pixbuf(pixbuf)
        else:
            self._show_icon(_MISSING_ICON)
        self._populate_facts(path)

    def _populate_facts(self, path: Path) -> None:
        self._size_label.set_text(f"Size: {_size_str(path)}")
        self._date_label.set_text(f"Date: {_mtime_str(path)}")
        self._path_label.set_text(f"Path: {path}")

    def _show_pixbuf(self, pixbuf: GdkPixbuf.Pixbuf) -> None:
        self._current_pixbuf = pixbuf
        self._picture.set_pixbuf(pixbuf)
        self._stack.set_visible_child_name("picture")

    def _show_icon(self, icon_name: str) -> None:
        self._current_pixbuf = None
        self._icon.set_from_icon_name(icon_name)
        self._stack.set_visible_child_name("icon")

    # ----- test introspection -----

    @property
    def current_icon_name(self) -> Optional[str]:
        if self._stack.get_visible_child_name() == "icon":
            return self._icon.get_icon_name()
        return None

    @property
    def current_pixbuf(self) -> Optional[GdkPixbuf.Pixbuf]:
        if self._stack.get_visible_child_name() == "picture":
            return self._current_pixbuf
        return None


def _size_str(path: Path) -> str:
    try:
        return humanize.naturalsize(path.stat().st_size)
    except OSError:
        return _MISSING


def _mtime_str(path: Path) -> str:
    try:
        return datetime.fromtimestamp(path.stat().st_mtime).strftime(_DT_FORMAT)
    except OSError:
        return _MISSING
