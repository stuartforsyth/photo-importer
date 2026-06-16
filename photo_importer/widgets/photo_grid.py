from __future__ import annotations

from typing import Iterable

import gi

gi.require_version("Gtk", "4.0")

from gi.repository import Gio, GObject, Gtk  # noqa: E402

from photo_importer.models import PhotoFile
from photo_importer.widgets.photo_tile import PhotoTile

_MIN_COLUMNS = 1
_MAX_COLUMNS = 20


class PhotoFileItem(GObject.Object):
    """GObject wrapper so PhotoFile instances can live in a Gio.ListStore."""

    __gtype_name__ = "PhotoImporterPhotoFileItem"

    def __init__(self, photo: PhotoFile) -> None:
        super().__init__()
        self.photo = photo


class PhotoGrid(Gtk.Box):
    __gsignals__ = {
        "selection-changed": (GObject.SignalFlags.RUN_LAST, None, ()),
    }

    def __init__(self) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.add_css_class("photo-grid")

        self._store: Gio.ListStore = Gio.ListStore.new(PhotoFileItem)
        self._selection: Gtk.MultiSelection = Gtk.MultiSelection.new(self._store)

        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", self._on_factory_setup)
        factory.connect("bind", self._on_factory_bind)
        factory.connect("unbind", self._on_factory_unbind)

        self._gridview = Gtk.GridView.new(self._selection, factory)
        self._gridview.set_min_columns(_MIN_COLUMNS)
        self._gridview.set_max_columns(_MAX_COLUMNS)
        self._gridview.set_enable_rubberband(False)

        scroller = Gtk.ScrolledWindow()
        scroller.set_child(self._gridview)
        scroller.set_vexpand(True)
        scroller.set_hexpand(True)
        self.append(scroller)

        # Per-bound-listitem state. Keyed by id(list_item) so we can disconnect
        # signal handlers on unbind without setting attributes on the GObject.
        self._bound: dict[int, dict] = {}

        # Suppresses the tile toggle handler while we sync checkbox state
        # from the MultiSelection, preventing a feedback loop.
        self._syncing = False

        self._selection.connect("selection-changed", self._on_selection_changed)

    # ----- public API -----

    def load(self, photos: Iterable[PhotoFile]) -> None:
        self._store.remove_all()
        for photo in photos:
            self._store.append(PhotoFileItem(photo))

    def select_all(self) -> None:
        self._selection.select_all()

    def deselect_all(self) -> None:
        self._selection.unselect_all()

    @property
    def selected_photos(self) -> list[PhotoFile]:
        bitset = self._selection.get_selection()
        size = bitset.get_size()
        return [
            self._store.get_item(bitset.get_nth(i)).photo
            for i in range(size)
        ]

    # ----- factory callbacks -----

    def _on_factory_setup(self, _factory, list_item: Gtk.ListItem) -> None:
        tile = PhotoTile()
        list_item.set_child(tile)
        # Disable the GridView's intrinsic click-to-select so the PhotoTile's
        # own click gesture is the sole driver of selection state.
        list_item.set_selectable(False)
        list_item.set_activatable(False)

        def on_toggled(checkbox: Gtk.CheckButton) -> None:
            if self._syncing:
                return
            position = list_item.get_position()
            if position == Gtk.INVALID_LIST_POSITION:
                return
            if checkbox.get_active():
                self._selection.select_item(position, False)
            else:
                self._selection.unselect_item(position)

        tile.connect_toggled(on_toggled)

    def _on_factory_bind(self, _factory, list_item: Gtk.ListItem) -> None:
        item: PhotoFileItem = list_item.get_item()
        tile: PhotoTile = list_item.get_child()
        position = list_item.get_position()

        tile.bind(item.photo)
        self._sync_tile_to_selection(tile, position)

        def on_sel_range(_model, changed_pos: int, n_items: int) -> None:
            cur_pos = list_item.get_position()
            if cur_pos == Gtk.INVALID_LIST_POSITION:
                return
            if not (changed_pos <= cur_pos < changed_pos + n_items):
                return
            self._sync_tile_to_selection(tile, cur_pos)

        handler_id = self._selection.connect("selection-changed", on_sel_range)
        self._bound[id(list_item)] = {"handler_id": handler_id}

    def _on_factory_unbind(self, _factory, list_item: Gtk.ListItem) -> None:
        state = self._bound.pop(id(list_item), None)
        if state is not None:
            self._selection.disconnect(state["handler_id"])

    # ----- sync helpers -----

    def _sync_tile_to_selection(self, tile: PhotoTile, position: int) -> None:
        new_state = self._selection.is_selected(position)
        if tile.selected == new_state:
            return
        self._syncing = True
        try:
            tile.selected = new_state
        finally:
            self._syncing = False

    def _on_selection_changed(self, _model, _position: int, _n_items: int) -> None:
        self.emit("selection-changed")
