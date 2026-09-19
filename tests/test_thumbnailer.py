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


# ----- speed: JPEG draft decode + cancellation -----

def test_large_jpeg_is_decoded_at_reduced_size(tmp_path, monkeypatch):
    p = _make_jpeg(tmp_path, size=(4000, 3000))
    seen: list[tuple[int, int]] = []
    real_fit = thumbnailer.ImageOps.fit

    def spy(img, size, *a, **k):
        seen.append(img.size)
        return real_fit(img, size, *a, **k)

    monkeypatch.setattr(thumbnailer.ImageOps, "fit", spy)
    pixbuf = thumbnailer._generate(p)

    assert (pixbuf.get_width(), pixbuf.get_height()) == THUMB_SIZE
    # DCT scaling means we never decode the full 4000x3000 frame.
    assert seen[0][0] < 4000


def test_cancel_pending_drops_queued_work(tmp_path, monkeypatch):
    import threading

    release = threading.Event()
    started: list[Path] = []

    def slow_generate(path):
        started.append(path)
        release.wait(5)
        raise RuntimeError("not needed")

    monkeypatch.setattr(thumbnailer, "_generate", slow_generate)
    th = Thumbnailer()
    try:
        photos = [_photo(tmp_path / f"{i}.jpg") for i in range(60)]
        for photo in photos:
            th.request(photo, lambda p, pb: None)
        _spin_until(lambda: len(started) >= thumbnailer._MAX_WORKERS)

        th.cancel_pending()
        release.set()
        _spin_until(lambda: False, timeout=0.3)

        # Only the jobs already running when we cancelled ever started.
        assert len(started) == thumbnailer._MAX_WORKERS
    finally:
        release.set()
        th.shutdown()


# ----- quick EXIF-thumbnail preview -----

def test_orientation_table_covers_all_exif_rotations():
    assert set(thumbnailer._ORIENTATION_OPS) == {2, 3, 4, 5, 6, 7, 8}


def test_quick_preview_uses_embedded_exif_thumbnail(tmp_path, monkeypatch):
    import io as _io

    buf = _io.BytesIO()
    Image.new("RGB", (160, 120), "blue").save(buf, format="JPEG")
    p = tmp_path / "IMG.jpg"
    p.write_bytes(b"\xff\xd8" + b"\0" * 1000)   # content irrelevant: exifread is stubbed

    orientation = types.SimpleNamespace(values=[6])
    monkeypatch.setattr(
        thumbnailer.exifread,
        "process_file",
        lambda *_a, **_k: {"JPEGThumbnail": buf.getvalue(), "Image Orientation": orientation},
    )
    pixbuf = thumbnailer._quick_preview(p)
    assert (pixbuf.get_width(), pixbuf.get_height()) == THUMB_SIZE


def test_quick_preview_returns_none_without_embedded_thumbnail(tmp_path):
    p = _make_jpeg(tmp_path)          # PIL-written JPEG has no EXIF thumbnail
    assert thumbnailer._quick_preview(p) is None


def test_preview_arrives_before_full_thumbnail_and_never_after(tmp_path, monkeypatch):
    import threading

    gate = threading.Event()
    preview_px = object()
    monkeypatch.setattr(thumbnailer, "_quick_preview", lambda _p: preview_px)

    def slow_full(_p):
        gate.wait(5)
        return "full"

    monkeypatch.setattr(thumbnailer, "_generate", slow_full)
    th = Thumbnailer()
    try:
        photo = _photo(tmp_path / "a.jpg")
        events: list[str] = []
        th.request(
            photo,
            lambda p, pb: events.append("full"),
            lambda p, pb: events.append("preview"),
        )
        assert _spin_until(lambda: "preview" in events)
        assert events == ["preview"]          # preview shown while full still decoding
        gate.set()
        assert _spin_until(lambda: "full" in events)
        assert events == ["preview", "full"]
    finally:
        gate.set()
        th.shutdown()


def test_late_preview_never_replaces_full_thumbnail(tmp_path, monkeypatch):
    import threading

    gate = threading.Event()

    def slow_preview(_p):
        gate.wait(5)
        return object()

    monkeypatch.setattr(thumbnailer, "_quick_preview", slow_preview)
    monkeypatch.setattr(thumbnailer, "_generate", lambda _p: "full")
    th = Thumbnailer()
    try:
        photo = _photo(tmp_path / "a.jpg")
        events: list[str] = []
        th.request(
            photo,
            lambda p, pb: events.append("full"),
            lambda p, pb: events.append("preview"),
        )
        assert _spin_until(lambda: "full" in events)
        gate.set()
        _spin_until(lambda: False, timeout=0.3)
        assert events == ["full"]
    finally:
        gate.set()
        th.shutdown()
