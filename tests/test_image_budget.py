"""SEC-048: refuse oversized images from the container header before decode.

Pillow's Image.open reads PNG IHDR / JPEG SOF dimensions and does not
allocate the raster. Image.load does. A header over MAX_IMAGE_PIXELS must
be refused before that allocation.
"""

from __future__ import annotations

import io
import json
import shutil
import struct
import subprocess
import zlib
from pathlib import Path

import pytest
from PIL import Image

from spectrallock.engine import MAX_IMAGE_PIXELS, load_rgb, load_rgb_bytes

ROOT = Path(__file__).resolve().parents[1]
OVERLAY = ROOT / "workers" / "download-tracker" / "src" / "overlay.js"


def _png_chunk(tag: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(tag + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)


def _png_header(width: int, height: int) -> bytes:
    """PNG whose IHDR declares width×height. The IDAT is not that raster."""
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    idat = zlib.compress(b"\x00" * 8)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", idat)
        + _png_chunk(b"IEND", b"")
    )


def _jpeg_header(width: int, height: int) -> bytes:
    """JPEG with SOF0 dimensions and an SOS marker, and no scan payload.

    Pillow identifies the file as JPEG only after SOS. The scan is empty, so
    a full decode allocates width×height and then fails. The header check
    must refuse before that allocation.
    """
    if not (1 <= width <= 65535 and 1 <= height <= 65535):
        raise ValueError("JPEG SOF dimensions are 16-bit")
    sof = bytes(
        [
            0xFF,
            0xC0,
            0x00,
            0x11,
            0x08,
            (height >> 8) & 0xFF,
            height & 0xFF,
            (width >> 8) & 0xFF,
            width & 0xFF,
            0x03,
            0x01,
            0x11,
            0x00,
            0x02,
            0x11,
            0x00,
            0x03,
            0x11,
            0x00,
        ]
    )
    sos = bytes(
        [
            0xFF,
            0xDA,
            0x00,
            0x0C,
            0x03,
            0x01,
            0x00,
            0x02,
            0x00,
            0x03,
            0x00,
            0x00,
            0x3F,
            0x00,
        ]
    )
    return b"\xFF\xD8" + sof + sos + b"\xFF\xD9"


def _tiny_png(size: tuple[int, int] = (2, 2)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, (12, 24, 48)).save(buf, format="PNG")
    return buf.getvalue()


class _PixelAllocations:
    """Record Pillow raster allocations and refuse anything over the cap.

    Image.core.new is the buffer Pillow creates inside Image.load. The guard
    raises before a large buffer exists so the test itself stays small.
    """

    def __init__(self, monkeypatch: pytest.MonkeyPatch, limit: int) -> None:
        self.calls: list[tuple[int, int]] = []
        real_new = Image.core.new

        def guarded(mode, size, *args, **kwargs):
            width, height = int(size[0]), int(size[1])
            self.calls.append((width, height))
            if width > limit or height > limit or width * height > limit:
                raise MemoryError("pixel buffer over the test budget")
            return real_new(mode, size, *args, **kwargs)

        monkeypatch.setattr(Image.core, "new", guarded)


def test_png_over_cap_refused_before_allocation(monkeypatch, tmp_path) -> None:
    guard = _PixelAllocations(monkeypatch, MAX_IMAGE_PIXELS)
    raw = _png_header(8000, 8000)
    assert 8000 * 8000 > MAX_IMAGE_PIXELS
    assert len(raw) < 1024

    with pytest.raises(ValueError, match="too big"):
        load_rgb_bytes(raw)
    assert guard.calls == []

    path = tmp_path / "wide.png"
    path.write_bytes(raw)
    with pytest.raises(ValueError, match="too big"):
        load_rgb(str(path))
    assert guard.calls == []


def test_jpeg_over_cap_refused_before_allocation(monkeypatch) -> None:
    guard = _PixelAllocations(monkeypatch, MAX_IMAGE_PIXELS)
    raw = _jpeg_header(8000, 8000)
    assert 8000 * 8000 > MAX_IMAGE_PIXELS
    assert len(raw) < 64

    with pytest.raises(ValueError, match="too big"):
        load_rgb_bytes(raw)
    assert guard.calls == []


def test_pillow_hard_ceiling_refused_as_too_big(monkeypatch) -> None:
    guard = _PixelAllocations(monkeypatch, MAX_IMAGE_PIXELS)
    raw = _png_header(50000, 50000)
    assert 50000 * 50000 > 2 * Image.MAX_IMAGE_PIXELS

    with pytest.raises(ValueError, match="too big"):
        load_rgb_bytes(raw)
    assert guard.calls == []


def test_cap_is_applied_before_decode(monkeypatch) -> None:
    """A real 2×2 PNG decodes cleanly. Over a lowered cap it must not."""
    raw = _tiny_png()
    monkeypatch.setattr("spectrallock.engine.MAX_IMAGE_PIXELS", 1)
    guard = _PixelAllocations(monkeypatch, 1)

    with pytest.raises(ValueError, match="too big"):
        load_rgb_bytes(raw)
    assert guard.calls == []


def test_image_at_patched_cap_still_decodes(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr("spectrallock.engine.MAX_IMAGE_PIXELS", 4)
    raw = _tiny_png()
    rgb = load_rgb_bytes(raw)
    assert rgb.shape == (2, 2, 3)
    assert rgb.dtype.name == "float32"
    assert float(rgb[0, 0, 0]) == pytest.approx(12 / 255, abs=1e-6)
    path = tmp_path / "tiny.png"
    path.write_bytes(raw)
    from_path = load_rgb(str(path))
    assert from_path.shape == (2, 2, 3)
    assert float(from_path[0, 0, 1]) == pytest.approx(24 / 255, abs=1e-6)


def test_disallowed_format_refused_before_decode(monkeypatch) -> None:
    buf = io.BytesIO()
    Image.new("RGB", (4, 4), (9, 8, 7)).save(buf, format="GIF")
    guard = _PixelAllocations(monkeypatch, MAX_IMAGE_PIXELS)

    with pytest.raises(ValueError, match="not a picture"):
        load_rgb_bytes(buf.getvalue())
    assert guard.calls == []


def test_small_jpeg_and_empty_and_garbage_unchanged() -> None:
    buf = io.BytesIO()
    Image.new("RGB", (3, 2), (1, 2, 3)).save(buf, format="JPEG", quality=90)
    rgb = load_rgb_bytes(buf.getvalue())
    assert rgb.shape == (2, 3, 3)

    with pytest.raises(ValueError, match="No picture"):
        load_rgb_bytes(b"")
    with pytest.raises(ValueError, match="not a picture"):
        load_rgb_bytes(b"this is not a picture")


def test_jpeg_fixture_is_identified_before_decode() -> None:
    """The fixture must be a JPEG Pillow will open. SOS is what makes it one."""
    raw = _jpeg_header(8000, 8000)
    assert b"\xff\xda" in raw
    img = Image.open(io.BytesIO(raw))
    try:
        assert img.format == "JPEG"
        assert img.size == (8000, 8000)
        assert img.tile, "SOS must register a decode tile"
    finally:
        img.close()


def test_unredact_refuses_oversized_header_before_decode(monkeypatch) -> None:
    from spectrallock.unredact import _load_any_rgb

    guard = _PixelAllocations(monkeypatch, MAX_IMAGE_PIXELS)
    raw = _jpeg_header(8000, 8000)
    assert _load_any_rgb(raw) is None
    assert guard.calls == []

    buf = io.BytesIO()
    Image.new("P", (4, 4), 1).save(buf, format="GIF")
    rgb = _load_any_rgb(buf.getvalue())
    assert rgb is not None and rgb.shape == (4, 4, 3)


def test_scan_image_cites_header_without_decoding(monkeypatch) -> None:
    from spectrallock.recover.scan import scan_image

    guard = _PixelAllocations(monkeypatch, MAX_IMAGE_PIXELS)
    raw = _png_header(8000, 8000)
    out = scan_image(raw, filename="bomb.png", kind="png")
    dims = [hit for hit in out["hits"] if hit["kind"] == "image-dims"]
    assert len(dims) == 1
    assert dims[0]["width"] == 8000 and dims[0]["height"] == 8000
    assert dims[0]["decoded"] is False
    assert guard.calls == []

    small = scan_image(_tiny_png(), filename="tiny.png", kind="png")
    small_dims = [hit for hit in small["hits"] if hit["kind"] == "image-dims"]
    assert small_dims and small_dims[0]["width"] == 2
    assert "decoded" not in small_dims[0]


def test_worker_decode_png_refuses_header_before_inflate() -> None:
    node = shutil.which("node")
    assert node, "node is required to execute overlay decodePng"
    bomb = list(_png_header(8000, 8000))
    small = list(_tiny_png())
    script = f"""
import {{ decodePng, MAX_IMAGE_PIXELS }} from {json.dumps(str(OVERLAY))};
if (MAX_IMAGE_PIXELS !== 40000000) throw new Error("cap " + MAX_IMAGE_PIXELS);
const bomb = Uint8Array.from({json.dumps(bomb)});
const small = Uint8Array.from({json.dumps(small)});
let message = "";
try {{
  await decodePng(bomb);
}} catch (err) {{
  message = String(err && err.message || err);
}}
if (!message.includes("too big")) throw new Error("expected too big, got " + message);
const ok = await decodePng(small);
if (ok.w !== 2 || ok.h !== 2) throw new Error("small " + ok.w + "x" + ok.h);
process.stdout.write(JSON.stringify({{ ok: true, pixels: ok.w * ok.h }}));
"""
    raw = subprocess.check_output([node, "--input-type=module", "-e", script], text=True)
    body = json.loads(raw)
    assert body["ok"] is True
    assert body["pixels"] == 4
