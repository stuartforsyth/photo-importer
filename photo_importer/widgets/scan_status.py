from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")

from gi.repository import Gtk  # noqa: E402


class ScanStatus(Gtk.Box):
    """Progress strip shown while files are being found and processed.

    A one-line message above a progress bar. Hidden until first used so it
    takes no space when idle.
    """

    def __init__(self) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.add_css_class("scan-status")

        self._label = Gtk.Label(xalign=0.0)
        self._label.add_css_class("dim-label")
        self._bar = Gtk.ProgressBar()
        self.append(self._label)
        self.append(self._bar)
        self.set_visible(False)

    @property
    def text(self) -> str:
        return self._label.get_text()

    @property
    def fraction(self) -> float:
        return self._bar.get_fraction()

    def show_indeterminate(self, text: str) -> None:
        """Unknown total (still walking the folder): pulse the bar."""
        self._label.set_text(text)
        self._bar.pulse()
        self.set_visible(True)

    def show_progress(self, text: str, fraction: float) -> None:
        self._label.set_text(text)
        self._bar.set_fraction(max(0.0, min(1.0, fraction)))
        self.set_visible(True)

    def hide_status(self) -> None:
        self.set_visible(False)
