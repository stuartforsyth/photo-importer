from __future__ import annotations

import gi
import pytest

gi.require_version("Adw", "1")
gi.require_version("Gtk", "4.0")

from gi.repository import Adw, Gtk  # noqa: E402

from photo_importer.models import ConflictPolicy
from photo_importer.widgets.conflict_dialog import (
    RESPONSE_CANCEL,
    RESPONSE_CONTINUE,
    ConflictPolicyDialog,
)


@pytest.fixture(scope="module", autouse=True)
def _gtk_init():
    if not Gtk.init_check():
        pytest.skip("no display available for GTK widget tests")
    Adw.init()


# ----- construction -----

def test_construction_succeeds():
    dlg = ConflictPolicyDialog(conflict_count=3)
    assert isinstance(dlg, Adw.MessageDialog)


def test_body_contains_conflict_count():
    dlg = ConflictPolicyDialog(conflict_count=7)
    assert "7" in dlg.get_body()


def test_heading_set():
    dlg = ConflictPolicyDialog(conflict_count=1)
    assert "Conflict" in dlg.get_heading()


# ----- radios -----

def test_exactly_four_radio_options_present():
    dlg = ConflictPolicyDialog(conflict_count=1)
    assert len(dlg._radios) == 4
    assert set(dlg._radios) == {
        ConflictPolicy.OVERWRITE_ALL,
        ConflictPolicy.SKIP_ALL,
        ConflictPolicy.KEEP_BOTH,
        ConflictPolicy.DECIDE_EACH,
    }


def test_decide_each_is_default_selection():
    dlg = ConflictPolicyDialog(conflict_count=1)
    assert dlg.chosen_policy is ConflictPolicy.DECIDE_EACH


def test_default_resets_on_each_construction():
    # Even after a previous dialog had a non-default radio selected, a fresh
    # instance must start back at DECIDE_EACH per FR-54 (no persistence).
    first = ConflictPolicyDialog(conflict_count=1)
    first._radios[ConflictPolicy.OVERWRITE_ALL].set_active(True)
    assert first.chosen_policy is ConflictPolicy.OVERWRITE_ALL

    second = ConflictPolicyDialog(conflict_count=1)
    assert second.chosen_policy is ConflictPolicy.DECIDE_EACH


def test_radios_are_mutually_exclusive():
    dlg = ConflictPolicyDialog(conflict_count=1)
    dlg._radios[ConflictPolicy.SKIP_ALL].set_active(True)
    actives = [p for p, r in dlg._radios.items() if r.get_active()]
    assert actives == [ConflictPolicy.SKIP_ALL]


def test_chosen_policy_reflects_each_option():
    dlg = ConflictPolicyDialog(conflict_count=1)
    for policy in dlg._radios:
        dlg._radios[policy].set_active(True)
        assert dlg.chosen_policy is policy


# ----- responses -----

def test_cancel_and_continue_responses_present():
    dlg = ConflictPolicyDialog(conflict_count=1)
    assert dlg.has_response(RESPONSE_CANCEL)
    assert dlg.has_response(RESPONSE_CONTINUE)


def test_continue_is_default_and_suggested():
    dlg = ConflictPolicyDialog(conflict_count=1)
    assert dlg.get_default_response() == RESPONSE_CONTINUE
    assert (
        dlg.get_response_appearance(RESPONSE_CONTINUE)
        == Adw.ResponseAppearance.SUGGESTED
    )


def test_close_response_is_cancel():
    dlg = ConflictPolicyDialog(conflict_count=1)
    assert dlg.get_close_response() == RESPONSE_CANCEL
