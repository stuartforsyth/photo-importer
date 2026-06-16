from __future__ import annotations

from typing import Optional

import gi

gi.require_version("Adw", "1")
gi.require_version("Gtk", "4.0")

from gi.repository import Adw, Gtk  # noqa: E402

from photo_importer.models import ConflictPolicy

RESPONSE_CANCEL = "cancel"
RESPONSE_CONTINUE = "continue"

_DEFAULT_POLICY = ConflictPolicy.DECIDE_EACH

# (policy, label, subtitle) — order matches UI spec §6a.
_POLICY_OPTIONS: list[tuple[ConflictPolicy, str, str]] = [
    (
        ConflictPolicy.OVERWRITE_ALL,
        "Overwrite all",
        "Replace every conflicting file.",
    ),
    (
        ConflictPolicy.SKIP_ALL,
        "Skip all",
        "Keep existing files; do not transfer conflicting sources. "
        "(Move mode: sources for skipped files are NOT deleted.)",
    ),
    (
        ConflictPolicy.KEEP_BOTH,
        "Keep both",
        "Append _1, _2 to new files to keep both versions.",
    ),
    (
        ConflictPolicy.DECIDE_EACH,
        "Decide each",
        "Review each conflict individually.",
    ),
]


class ConflictPolicyDialog(Adw.MessageDialog):
    """Pre-flight conflict policy dialog (FR-49).

    Caller connects to the standard Adw response signal; on RESPONSE_CONTINUE,
    read ``chosen_policy``. RESPONSE_CANCEL (or close) means abort.
    """

    __gtype_name__ = "PhotoImporterConflictPolicyDialog"

    def __init__(
        self,
        conflict_count: int,
        *,
        parent: Optional[Gtk.Window] = None,
    ) -> None:
        body = (
            f"{conflict_count} files already exist at the destination.\n"
            "How do you want to proceed?"
        )
        super().__init__(
            transient_for=parent,
            heading="Destination Conflicts",
            body=body,
            close_response=RESPONSE_CANCEL,
        )

        self._radios: dict[ConflictPolicy, Gtk.CheckButton] = {}
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)

        group_leader: Optional[Gtk.CheckButton] = None
        for policy, label, subtitle in _POLICY_OPTIONS:
            radio = Gtk.CheckButton(label=label)
            if group_leader is None:
                group_leader = radio
            else:
                radio.set_group(group_leader)

            sub = Gtk.Label(label=subtitle, xalign=0.0, wrap=True)
            sub.add_css_class("dim-label")
            sub.add_css_class("caption")
            sub.set_margin_start(24)

            row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            row.append(radio)
            row.append(sub)
            box.append(row)
            self._radios[policy] = radio

        # FR-54: always default to DECIDE_EACH; never persist prior choice.
        self._radios[_DEFAULT_POLICY].set_active(True)

        self.set_extra_child(box)
        self.add_response(RESPONSE_CANCEL, "Cancel")
        self.add_response(RESPONSE_CONTINUE, "Continue")
        self.set_default_response(RESPONSE_CONTINUE)
        self.set_response_appearance(
            RESPONSE_CONTINUE, Adw.ResponseAppearance.SUGGESTED
        )

    @property
    def chosen_policy(self) -> ConflictPolicy:
        for policy, radio in self._radios.items():
            if radio.get_active():
                return policy
        return _DEFAULT_POLICY  # unreachable: radios are a group
