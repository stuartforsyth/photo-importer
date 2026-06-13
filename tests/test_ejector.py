from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from photo_importer.core import ejector
from photo_importer.core.ejector import (
    _decode_octal_escapes,
    _parse_mounts,
    eject,
    find_device,
)


MOUNTS_FIXTURE = (
    "proc /proc proc rw 0 0\n"
    "sysfs /sys sysfs rw 0 0\n"
    "/dev/sda2 / ext4 rw,relatime 0 0\n"
    "/dev/sdb1 /run/media/stuart/EOS_DIGITAL vfat rw,uid=1000 0 0\n"
    "/dev/sdc1 /run/media/stuart/SD\\040Card ext4 rw 0 0\n"
)


@pytest.fixture
def fake_mounts(tmp_path, monkeypatch):
    p = tmp_path / "mounts"
    p.write_text(MOUNTS_FIXTURE)
    monkeypatch.setattr(ejector, "_MOUNTS_PATH", p)
    return p


def test_decode_octal_escape_space():
    assert _decode_octal_escapes("SD\\040Card") == "SD Card"


def test_decode_octal_escape_tab_and_backslash():
    assert _decode_octal_escapes("a\\011b") == "a\tb"
    assert _decode_octal_escapes("a\\134b") == "a\\b"


def test_decode_octal_escape_leaves_normal_text_alone():
    assert _decode_octal_escapes("no escapes here") == "no escapes here"


def test_parse_mounts_basic_entries():
    mounts = _parse_mounts(MOUNTS_FIXTURE)
    assert mounts[Path("/")] == "/dev/sda2"
    assert mounts[Path("/run/media/stuart/EOS_DIGITAL")] == "/dev/sdb1"
    assert mounts[Path("/proc")] == "proc"


def test_parse_mounts_decodes_escaped_spaces_in_mountpoint():
    mounts = _parse_mounts(MOUNTS_FIXTURE)
    assert mounts[Path("/run/media/stuart/SD Card")] == "/dev/sdc1"


def test_parse_mounts_skips_blank_and_short_lines():
    mounts = _parse_mounts("\n\nbroken\n/dev/sda1 / ext4 rw 0 0\n")
    assert mounts == {Path("/"): "/dev/sda1"}


def test_find_device_returns_device_for_known_mount(fake_mounts):
    assert find_device(Path("/run/media/stuart/EOS_DIGITAL")) == "/dev/sdb1"


def test_find_device_returns_none_for_unknown_mount(fake_mounts):
    assert find_device(Path("/nowhere")) is None


def test_find_device_returns_none_when_mounts_unreadable(tmp_path, monkeypatch):
    monkeypatch.setattr(ejector, "_MOUNTS_PATH", tmp_path / "does-not-exist")
    assert find_device(Path("/run/media/stuart/EOS_DIGITAL")) is None


def test_eject_returns_false_when_udisksctl_not_installed(fake_mounts, monkeypatch):
    def fake_run(*args, **kwargs):
        raise FileNotFoundError("udisksctl")
    monkeypatch.setattr(ejector.subprocess, "run", fake_run)

    ok, msg = eject(Path("/run/media/stuart/EOS_DIGITAL"))
    assert ok is False
    assert "udisksctl" in msg


def test_eject_returns_true_on_zero_exit(fake_mounts, monkeypatch):
    captured: list[list[str]] = []

    def fake_run(cmd, **kwargs):
        captured.append(cmd)
        return subprocess.CompletedProcess(args=cmd, returncode=0, stdout="", stderr="")

    monkeypatch.setattr(ejector.subprocess, "run", fake_run)

    ok, msg = eject(Path("/run/media/stuart/EOS_DIGITAL"))
    assert ok is True
    assert msg == ""
    assert captured == [["udisksctl", "power-off", "-b", "/dev/sdb1"]]


def test_eject_returns_false_on_nonzero_exit_with_stderr(fake_mounts, monkeypatch):
    def fake_run(cmd, **kwargs):
        return subprocess.CompletedProcess(
            args=cmd, returncode=1, stdout="", stderr="Error: drive busy\n"
        )
    monkeypatch.setattr(ejector.subprocess, "run", fake_run)

    ok, msg = eject(Path("/run/media/stuart/EOS_DIGITAL"))
    assert ok is False
    assert "drive busy" in msg


def test_eject_returns_false_on_nonzero_exit_with_empty_output(fake_mounts, monkeypatch):
    def fake_run(cmd, **kwargs):
        return subprocess.CompletedProcess(args=cmd, returncode=2, stdout="", stderr="")
    monkeypatch.setattr(ejector.subprocess, "run", fake_run)

    ok, msg = eject(Path("/run/media/stuart/EOS_DIGITAL"))
    assert ok is False
    assert "2" in msg  # falls back to "exited with status 2"


def test_eject_returns_false_on_timeout(fake_mounts, monkeypatch):
    def fake_run(cmd, **kwargs):
        raise subprocess.TimeoutExpired(cmd=cmd, timeout=30)
    monkeypatch.setattr(ejector.subprocess, "run", fake_run)

    ok, msg = eject(Path("/run/media/stuart/EOS_DIGITAL"))
    assert ok is False
    assert "timed out" in msg


def test_eject_returns_false_when_mount_unknown(fake_mounts, monkeypatch):
    # subprocess.run should never be reached
    def fake_run(*args, **kwargs):
        raise AssertionError("subprocess.run must not be called when mount unknown")
    monkeypatch.setattr(ejector.subprocess, "run", fake_run)

    ok, msg = eject(Path("/nowhere"))
    assert ok is False
    assert "/nowhere" in msg
