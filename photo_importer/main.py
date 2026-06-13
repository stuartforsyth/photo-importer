import sys

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gtk  # noqa: E402


class _StubApp(Adw.Application):
    def __init__(self) -> None:
        super().__init__(application_id="io.github.photo_importer")

    def do_activate(self) -> None:
        window = self.props.active_window
        if window is None:
            window = Adw.ApplicationWindow(application=self)
            window.set_title("Photo Importer")
            window.set_default_size(900, 600)
            window.set_content(Adw.HeaderBar())
        window.present()


def main(argv: list[str] | None = None) -> int:
    app = _StubApp()
    return app.run(argv if argv is not None else sys.argv)
