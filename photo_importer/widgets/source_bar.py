from __future__ import annotations

from photo_importer.widgets._folder_picker_bar import FolderPickerBar


class SourceBar(FolderPickerBar):
    __gtype_name__ = "PhotoImporterSourceBar"

    def __init__(self) -> None:
        super().__init__(
            group_title="Source",
            button_label="Choose Source…",
            empty_title="No source selected",
            dialog_title="Select Source Folder",
        )
