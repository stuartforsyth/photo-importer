from __future__ import annotations

from photo_importer.widgets._folder_picker_bar import FolderPickerBar


class DestBar(FolderPickerBar):
    __gtype_name__ = "PhotoImporterDestBar"

    def __init__(self) -> None:
        super().__init__(
            group_title="Destination",
            button_label="Choose Destination…",
            empty_title="No destination selected",
            dialog_title="Select Destination Folder",
        )
