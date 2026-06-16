from __future__ import annotations

import logging

import gi

gi.require_version("Adw", "1")
gi.require_version("Gtk", "4.0")

from gi.repository import Adw  # noqa: E402

from photo_importer import settings as settings_mod
from photo_importer.window import MainWindow

logger = logging.getLogger(__name__)

APP_ID = "io.github.photo_importer"


class App(Adw.Application):
    def __init__(self) -> None:
        super().__init__(application_id=APP_ID)
        self._settings = settings_mod.load()
        self._window: MainWindow | None = None

    def do_activate(self) -> None:
        if self._window is None:
            self._window = MainWindow(application=self, settings=self._settings)
        self._window.present()

    def do_shutdown(self) -> None:
        if self._window is not None:
            self._window.shutdown()
        # MainWindow persists settings on every change, so this is a
        # belt-and-braces final save in case the most recent edit had not yet
        # been written by an in-flight callback.
        try:
            settings_mod.save(self._settings)
        except OSError as err:
            logger.warning("settings: final save failed: %s", err)
        Adw.Application.do_shutdown(self)
