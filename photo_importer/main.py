from __future__ import annotations

import sys

from photo_importer.app import App


def main(argv: list[str] | None = None) -> int:
    app = App()
    return app.run(argv if argv is not None else sys.argv)
