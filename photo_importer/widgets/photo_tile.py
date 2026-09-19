from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")

from gi.repository import Gtk, Pango  # noqa: E402

from photo_importer.models import PhotoFile

TILE_SIZE = 200
_PLACEHOLDER_ICON_PIXEL_SIZE = 64
_PHOTO_PLACEHOLDER_ICON = "image-missing"
_VIDEO_PLACEHOLDER_ICON = "video-x-generic-symbolic"
_VIDEO_CAPTION = "Video"
_NO_DATE_CAPTION = "No date"
_DATE_FORMAT = "%Y-%m-%d"

_STACK_PICTURE = "picture"
_STACK_PLACEHOLDER = "placeholder"


class PhotoTile(Gtk.Overlay):
    def __init__(self) -> None:
        super().__init__()
        self.add_css_class("photo-tile")
        self.set_size_request(TILE_SIZE, TILE_SIZE)

        self._image_stack = Gtk.Stack()
        self._image_stack.set_size_request(TILE_SIZE, TILE_SIZE)

        self._picture = Gtk.Picture()
        self._picture.set_can_shrink(True)
        self._picture.set_content_fit(Gtk.ContentFit.COVER)
        self._image_stack.add_named(self._picture, _STACK_PICTURE)

        self._placeholder = Gtk.Image()
        self._placeholder.set_pixel_size(_PLACEHOLDER_ICON_PIXEL_SIZE)
        self._placeholder.add_css_class("dim-label")
        self._image_stack.add_named(self._placeholder, _STACK_PLACEHOLDER)

        self.set_child(self._image_stack)

        self._checkbox = Gtk.CheckButton()
        self._checkbox.set_halign(Gtk.Align.START)
        self._checkbox.set_valign(Gtk.Align.START)
        self._checkbox.set_margin_top(6)
        self._checkbox.set_margin_start(6)
        # The overlay-level gesture handles every click; the checkbox is purely visual.
        self._checkbox.set_can_target(False)
        self.add_overlay(self._checkbox)

        caption_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        caption_box.add_css_class("tile-caption")
        caption_box.set_valign(Gtk.Align.END)
        caption_box.set_margin_start(6)
        caption_box.set_margin_end(6)
        caption_box.set_margin_bottom(6)
        caption_box.set_can_target(False)

        self._filename_label = Gtk.Label(xalign=0.0)
        self._filename_label.set_ellipsize(Pango.EllipsizeMode.END)
        self._filename_label.add_css_class("caption-heading")

        self._date_label = Gtk.Label(xalign=0.0)
        self._date_label.add_css_class("caption")

        caption_box.append(self._filename_label)
        caption_box.append(self._date_label)
        self.add_overlay(caption_box)

        click = Gtk.GestureClick()
        click.connect("released", self._on_clicked)
        self.add_controller(click)

        # Mirror checkbox state onto the overlay's CSS class so the stylesheet
        # can colour the 4 px accent border on selected tiles.
        self._checkbox.connect("toggled", self._on_checkbox_toggled)

        self._photo: PhotoFile | None = None

    def bind(self, photo: PhotoFile) -> None:
        self._photo = photo
        self._filename_label.set_text(photo.path.name)
        self._date_label.set_text(_caption_for(photo))
        self._update_picture(photo)

    def refresh_thumbnail(self) -> None:
        """Re-read the bound photo's thumbnail and caption (called when either
        arrives async)."""
        if self._photo is not None:
            self._date_label.set_text(_caption_for(self._photo))
            self._update_picture(self._photo)

    def _update_picture(self, photo: PhotoFile) -> None:
        if photo.is_video:
            self._placeholder.set_from_icon_name(_VIDEO_PLACEHOLDER_ICON)
            self._image_stack.set_visible_child_name(_STACK_PLACEHOLDER)
            return
        if photo.thumbnail is not None:
            self._picture.set_pixbuf(photo.thumbnail)
            self._image_stack.set_visible_child_name(_STACK_PICTURE)
            return
        self._placeholder.set_from_icon_name(_PHOTO_PLACEHOLDER_ICON)
        self._image_stack.set_visible_child_name(_STACK_PLACEHOLDER)

    @property
    def selected(self) -> bool:
        return self._checkbox.get_active()

    @selected.setter
    def selected(self, value: bool) -> None:
        self._checkbox.set_active(value)

    def connect_toggled(self, callback) -> int:
        return self._checkbox.connect("toggled", callback)

    def _on_clicked(self, _gesture, _n_press, _x, _y) -> None:
        self._checkbox.set_active(not self._checkbox.get_active())

    def _on_checkbox_toggled(self, button: Gtk.CheckButton) -> None:
        if button.get_active():
            self.add_css_class("selected")
        else:
            self.remove_css_class("selected")


def _caption_for(photo: PhotoFile) -> str:
    if photo.is_video:
        return _VIDEO_CAPTION
    if photo.metadata.capture_dt is not None:
        return photo.metadata.capture_dt.strftime(_DATE_FORMAT)
    return _NO_DATE_CAPTION
