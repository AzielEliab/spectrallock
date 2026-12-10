"""Follow-up bounds: inflate deadlock, chunk length, second IHDR, zlib cap, side cap."""

from __future__ import annotations

import json
import shutil
import struct
import subprocess
import zlib
from pathlib import Path

import pytest

from spectrallock.engine import (
    IMAGE_MEMORY_NOTE,
    MAX_IMAGE_SIDE,
    MAX_IMAGE_PIXELS,
    MAX_INFLATE_BYTES,
    InflateCapExceeded,
    inflate_capped,
    load_rgb_bytes,
)
from spectrallock.pdfhist import _inflate
from spectrallock.recover.scan import scan_image
from spectrallock.unredact import _inflate_stream, _load_any_rgb

ROOT = Path(__file__).resolve().parents[1]
OVERLAY = ROOT / "workers" / "download-tracker" / "src" / "overlay.js"


def _chunk(tag: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(tag + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)


def _ihdr(width: int, height: int) -> bytes:
    return struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)


def _png(chunks: list[tuple[bytes, bytes]]) -> bytes:
    body = b"".join(_chunk(tag, data) for tag, data in chunks)
    return b"\x89PNG\r\n\x1a\n" + body + _chunk(b"IEND", b"")


def _zero_rgb_png(width: int, height: int) -> bytes:
    raw = (b"\x00" * (1 + width * 3)) * height
    return _png([(b"IHDR", _ihdr(width, height)), (b"IDAT", zlib.compress(raw, 9))])


def _ztxt_png(text: bytes) -> bytes:
    payload = b"note\x00\x00" + zlib.compress(text)
    raw = b"\x00" + b"\x00\x00\x00"
    return _png([
        (b"IHDR", _ihdr(1, 1)),
        (b"zTXt", payload),
        (b"IDAT", zlib.compress(raw)),
    ])


def _run_node(script: str, *, timeout: float) -> subprocess.CompletedProcess[str]:
    node = shutil.which("node")
    assert node, "node is required"
    return subprocess.run(
        [node, "--input-type=module", "-e", script],
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def test_image_memory_note_states_the_budget() -> None:
    assert MAX_IMAGE_SIDE == 16_384
    assert MAX_IMAGE_PIXELS == 40_000_000
    assert MAX_INFLATE_BYTES == 16 * 1024 * 1024
    note = IMAGE_MEMORY_NOTE.lower()
    assert "16,384" in IMAGE_MEMORY_NOTE
    assert "40,000,000" in IMAGE_MEMORY_NOTE
    assert "gigabyte" in note
    assert "still decoded" in note


def test_side_cap_refuses_wide_header_before_decode(monkeypatch) -> None:
    from PIL import Image as ImageMod

    calls: list[tuple[int, int]] = []
    real_new = ImageMod.core.new

    def guarded(mode, size, *args, **kwargs):
        width, height = int(size[0]), int(size[1])
        calls.append((width, height))
        if width > MAX_IMAGE_SIDE or height > MAX_IMAGE_SIDE:
            raise MemoryError("side over the test budget")
        return real_new(mode, size, *args, **kwargs)

    monkeypatch.setattr(ImageMod.core, "new", guarded)
    raw = _png([(b"IHDR", _ihdr(MAX_IMAGE_SIDE + 1, 1)), (b"IDAT", zlib.compress(b"\x00" * 8))])
    with pytest.raises(ValueError, match="too big"):
        load_rgb_bytes(raw)
    assert calls == []
    assert _load_any_rgb(raw) is None
    assert calls == []


def test_inflate_cap_refuses_pdf_and_ztxt(monkeypatch) -> None:
    monkeypatch.setattr("spectrallock.engine.MAX_INFLATE_BYTES", 32)
    bomb = zlib.compress(b"A" * 200)
    small = zlib.compress(b"hello")
    assert inflate_capped(small) == b"hello"
    with pytest.raises(InflateCapExceeded):
        inflate_capped(bomb)
    with pytest.raises(InflateCapExceeded):
        _inflate_stream(bomb)
    with pytest.raises(InflateCapExceeded):
        _inflate(bomb)
    assert _inflate_stream(small) == b"hello"
    assert _inflate(small) == b"hello"
    assert inflate_capped(b"not zlib") is None

    plain = scan_image(_ztxt_png(b"hello"), filename="note.png", kind="png")
    assert any(item.get("preview", "").endswith("hello") for item in plain["metadata"])
    bomb_png = scan_image(_ztxt_png(b"B" * 200), filename="bomb.png", kind="png")
    flagged = [item for item in bomb_png["metadata"] if item.get("inflate_capped")]
    assert flagged
    assert "inflate cap" in flagged[0]["preview"]
    assert "B" * 50 not in flagged[0]["preview"]


def test_decode_png_large_zeros_finishes() -> None:
    png = list(_zero_rgb_png(2000, 2000))
    script = f"""
import {{ decodePng }} from {json.dumps(str(OVERLAY))};
const timer = setTimeout(() => {{
  process.stderr.write("deadlock");
  process.exit(2);
}}, 8000);
const out = await decodePng(Uint8Array.from({json.dumps(png)}));
clearTimeout(timer);
if (out.w !== 2000 || out.h !== 2000) {{
  process.stderr.write("size " + out.w + "x" + out.h);
  process.exit(3);
}}
process.stdout.write("ok");
"""
    proc = _run_node(script, timeout=20)
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "ok"


def test_decode_png_huge_chunk_length_does_not_loop() -> None:
    # IDAT length 0xFFFFFFF4. Read as a 32-bit wrap this is a negative step,
    # so the old offset advance stayed at 0 and the chunk loop never ended.
    ihdr = _chunk(b"IHDR", _ihdr(1, 1))
    raw = b"\x89PNG\r\n\x1a\n" + ihdr + b"\xff\xff\xff\xf4IDAT"
    script = f"""
import {{ decodePng }} from {json.dumps(str(OVERLAY))};
try {{
  await decodePng(Uint8Array.from({json.dumps(list(raw))}));
  process.stderr.write("decoded");
  process.exit(3);
}} catch (err) {{
  const message = String(err && err.message || err);
  if (!message.includes("exceeds the buffer")) {{
    process.stderr.write(message);
    process.exit(4);
  }}
}}
process.stdout.write("refused");
"""
    proc = _run_node(script, timeout=3)
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "refused"


def test_decode_png_rejects_second_ihdr_and_caps_the_first() -> None:
    two = list(_png([(b"IHDR", _ihdr(2, 2)), (b"IHDR", _ihdr(8, 8))]))
    wide_then_small = list(_png([
        (b"IHDR", _ihdr(8000, 8000)),
        (b"IHDR", _ihdr(1, 1)),
    ]))
    script = f"""
import {{ decodePng, MAX_IMAGE_SIDE }} from {json.dumps(str(OVERLAY))};
if (MAX_IMAGE_SIDE !== 16384) throw new Error("side " + MAX_IMAGE_SIDE);
async function messageOf(bytes) {{
  try {{
    await decodePng(Uint8Array.from(bytes));
    return "decoded";
  }} catch (err) {{
    return String(err && err.message || err);
  }}
}}
const second = await messageOf({json.dumps(two)});
const first = await messageOf({json.dumps(wide_then_small)});
process.stdout.write(JSON.stringify({{ second, first }}));
"""
    proc = _run_node(script, timeout=5)
    assert proc.returncode == 0, proc.stderr
    body = json.loads(proc.stdout)
    assert "second IHDR" in body["second"]
    assert "too big" in body["first"]
