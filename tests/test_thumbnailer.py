from __future__ import annotations

import sys
import time
import types
from pathlib import Path

import gi
import pytest

gi.require_version("Gtk", "4.0")
gi.require_version("GdkPixbuf", "2.0")

from gi.repository import GdkPixbuf, GLib, Gtk  # noqa: E402
from PIL import Image  # noqa: E402

from photo_importer.core import thumbnailer
from photo_importer.core.thumbnailer import THUMB_SIZE, Thumbnailer
from photo_importer.models import PhotoFile, PhotoMetadata


@pytest.fixture(scope="module", autouse=True)
def _gtk_init():
    if not Gtk.init_check():
        pytest.skip("no display available for GTK init")


def _photo(path: Path, *, is_video: bool = False) -> PhotoFile:
    return PhotoFile(path=path, metadata=PhotoMetadata(), is_video=is_video)


def _make_jpeg(tmp_path: Path, name: str = "IMG.jpg", size=(400, 300)) -> Path:
    p = tmp_path / name
    Image.new("RGB", size, "red").save(p, format="JPEG")
    return p


def _spin_until(predicate, timeout: float = 5.0) -> bool:
    ctx = GLib.MainContext.default()
    deadline = time.monotonic() + timeout
    while not predicate() and time.monotonic() < deadline:
        ctx.iteration(may_block=False)
        time.sleep(0.005)
    return bool(predicate())


# ----- video files -----

def test_video_request_sets_thumb_state_skipped_and_invokes_no_callback():
    th = Thumbnailer()
    try:
        photo = _photo(Path("/tmp/MVI.mp4"), is_video=True)
        received: list = []
        th.request(photo, lambda p, pb: received.append((p, pb)))

        _spin_until(lambda: False, timeout=0.1)

        assert photo.thumb_state == "skipped"
        assert received == []
    finally:
        th.shutdown()


def test_video_request_does_not_submit_executor_work():
    th = Thumbnailer()
    try:
        submitted: list = []
        real_submit = th._executor.submit

        def spy_submit(*args, **kwargs):
            submitted.append(args)
            return real_submit(*args, **kwargs)

        th._executor.submit = spy_submit  # type: ignore[assignment]
        photo = _photo(Path("/tmp/MVI.mov"), is_video=True)
        th.request(photo, lambda p, pb: None)
        assert submitted == []
    finally:
        th.shutdown()


# ----- JPEG path -----

def test_real_jpeg_produces_pixbuf_at_thumb_size(tmp_path):
    path = _make_jpeg(tmp_path)
    photo = _photo(path)
    received: list = []

    th = Thumbnailer()
    try:
        th.request(photo, lambda p, pb: received.append((p, pb)))
        assert _spin_until(lambda: len(received) == 1)
    finally:
        th.shutdown()

    delivered_photo, pixbuf = received[0]
    assert delivered_photo is photo
    assert isinstance(pixbuf, GdkPixbuf.Pixbuf)
    assert pixbuf.get_width() == THUMB_SIZE[0]
    assert pixbuf.get_height() == THUMB_SIZE[1]
    assert photo.thumb_state == "ready"


def test_request_sets_loading_state_synchronously(tmp_path):
    path = _make_jpeg(tmp_path)
    photo = _photo(path)
    th = Thumbnailer()
    try:
        th.request(photo, lambda p, pb: None)
        # State must transition before request() returns so callers can
        # render a "loading" indicator without waiting for the worker.
        assert photo.thumb_state == "loading"
    finally:
        th.shutdown()


# ----- RAW path (rawpy mocked) -----

class _FakeThumb:
    def __init__(self, data, fmt) -> None:
        self.data = data
        self.format = fmt


class _FakeRaw:
    """Stand-in for a rawpy handle; each test dials in one behaviour."""

    def __init__(self, *, thumb=None, thumb_error=None, postprocess_rgb=None) -> None:
        self._thumb = thumb
        self._thumb_error = thumb_error
        self._postprocess_rgb = postprocess_rgb

    def __enter__(self) -> "_FakeRaw":
        return self

    def __exit__(self, *exc) -> bool:
        return False

    def extract_thumb(self):
        if self._thumb_error is not None:
            raise self._thumb_error
        return self._thumb

    def postprocess(self):
        return self._postprocess_rgb


def _fake_rawpy_module():
    """A rawpy stand-in exposing the attributes the thumbnailer touches."""

    class LibRawError(Exception):
        pass

    return types.SimpleNamespace(
        ThumbFormat=types.SimpleNamespace(JPEG=object(), BITMAP=object()),
        LibRawError=LibRawError,
    )


def _run_raw_thumbnail(monkeypatch, tmp_path, raw: _FakeRaw, fake_rawpy) -> GdkPixbuf.Pixbuf:
    raw_path = tmp_path / "IMG.cr2"
    raw_path.write_bytes(b"not-a-real-raw")
    fake_rawpy.imread = lambda p: raw
    monkeypatch.setitem(sys.modules, "rawpy", fake_rawpy)

    photo = _photo(raw_path)
    received: list = []
    th = Thumbnailer()
    try:
        th.request(photo, lambda p, pb: received.append((p, pb)))
        assert _spin_until(lambda: len(received) == 1)
    finally:
        th.shutdown()

    _, pixbuf = received[0]
    assert photo.thumb_state == "ready"
    return pixbuf


def test_raw_extension_decodes_via_embedded_jpeg_thumb(tmp_path, monkeypatch):
    rawpy = _fake_rawpy_module()
    jpeg_bytes = _make_jpeg(tmp_path, "embedded.jpg").read_bytes()
    thumb = _FakeThumb(jpeg_bytes, rawpy.ThumbFormat.JPEG)

    pixbuf = _run_raw_thumbnail(monkeypatch, tmp_path, _FakeRaw(thumb=thumb), rawpy)

    assert isinstance(pixbuf, GdkPixbuf.Pixbuf)
    assert pixbuf.get_width() == THUMB_SIZE[0]
    assert pixbuf.get_height() == THUMB_SIZE[1]


def test_raw_bitmap_thumb_is_decoded_from_array(tmp_path, monkeypatch):
    import numpy as np

    rawpy = _fake_rawpy_module()
    rgb = np.zeros((300, 400, 3), dtype=np.uint8)
    thumb = _FakeThumb(rgb, rawpy.ThumbFormat.BITMAP)

    pixbuf = _run_raw_thumbnail(monkeypatch, tmp_path, _FakeRaw(thumb=thumb), rawpy)

    assert isinstance(pixbuf, GdkPixbuf.Pixbuf)
    assert pixbuf.get_width() == THUMB_SIZE[0]
    assert pixbuf.get_height() == THUMB_SIZE[1]


def test_raw_without_embedded_thumb_falls_back_to_full_decode(tmp_path, monkeypatch):
    import numpy as np

    rawpy = _fake_rawpy_module()
    rgb = np.zeros((300, 400, 3), dtype=np.uint8)
    raw = _FakeRaw(thumb_error=rawpy.LibRawError("no thumbnail"), postprocess_rgb=rgb)

    pixbuf = _run_raw_thumbnail(monkeypatch, tmp_path, raw, rawpy)

    assert isinstance(pixbuf, GdkPixbuf.Pixbuf)
    assert pixbuf.get_width() == THUMB_SIZE[0]
    assert pixbuf.get_height() == THUMB_SIZE[1]


# ----- error handling -----

def test_unreadable_file_yields_none_pixbuf_and_error_state(tmp_path):
    bad = tmp_path / "broken.jpg"
    bad.write_bytes(b"this is not a jpeg")

    photo = _photo(bad)
    received: list = []
    th = Thumbnailer()
    try:
        th.request(photo, lambda p, pb: received.append((p, pb)))
        assert _spin_until(lambda: len(received) == 1)
    finally:
        th.shutdown()

    _, pixbuf = received[0]
    assert pixbuf is None
    assert photo.thumb_state == "error"


# ----- main-loop dispatch -----

def test_callback_runs_on_gtk_main_loop(tmp_path):
    path = _make_jpeg(tmp_path)
    photo = _photo(path)
    main_ctx = GLib.MainContext.default()

    is_owner_flags: list[bool] = []
    th = Thumbnailer()
    try:
        th.request(photo, lambda p, pb: is_owner_flags.append(main_ctx.is_owner()))
        assert _spin_until(lambda: len(is_owner_flags) == 1)
    finally:
        th.shutdown()

    # is_owner() is True only on the thread that acquired the main context.
    # The worker thread can never own it, so this proves dispatch happened
    # on the main loop rather than directly from the executor.
    assert is_owner_flags == [True]


# ----- shutdown -----

def test_shutdown_does_not_raise_after_submitted_work(tmp_path):
    path = _make_jpeg(tmp_path)
    th = Thumbnailer()
    for _ in range(4):
        th.request(_photo(path), lambda p, pb: None)
    th.shutdown()  # must return without raising


def test_shutdown_is_idempotent():
    th = Thumbnailer()
    th.shutdown()
    th.shutdown()


def test_request_after_shutdown_is_noop():
    th = Thumbnailer()
    th.shutdown()
    photo = _photo(Path("/tmp/whatever.jpg"))
    th.request(photo, lambda p, pb: None)
    assert photo.thumb_state == "pending"
