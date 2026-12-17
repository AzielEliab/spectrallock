"""Follow-up bounds: inflate deadlock, chunk length, second IHDR, zlib cap, side cap."""

from __future__ import annotations

import base64
import gzip
import json
import shutil
import struct
import subprocess
import sys
import zlib
from pathlib import Path

import pytest

from spectrallock.engine import (
    IMAGE_MEMORY_NOTE,
    MAX_IMAGE_SIDE,
    MAX_IMAGE_PIXELS,
    MAX_INFLATE_BYTES,
    InflateCapExceeded,
    gzip_decompress_capped,
    inflate_capped,
    load_rgb_bytes,
)
from spectrallock.pdfhist import _inflate, _stream_payload as pdf_stream_payload
from spectrallock.recover.scan import scan_archive, scan_image
from spectrallock.unredact import (
    _inflate_stream,
    _load_any_rgb,
    _stream_payload as unredact_stream_payload,
    locate_png_chunks,
)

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
    assert MAX_IMAGE_PIXELS == 2_000_000
    assert MAX_INFLATE_BYTES == 16 * 1024 * 1024
    assert "16,384" in IMAGE_MEMORY_NOTE
    assert "2,000,000" in IMAGE_MEMORY_NOTE
    assert "145,116 KB" in IMAGE_MEMORY_NOTE
    assert "145,120 KB" in IMAGE_MEMORY_NOTE
    assert "105,732 KB" in IMAGE_MEMORY_NOTE
    assert "128 MB" in IMAGE_MEMORY_NOTE
    assert "still decoded" in IMAGE_MEMORY_NOTE
    assert "2026-12-17" in IMAGE_MEMORY_NOTE
    assert "local sample" in IMAGE_MEMORY_NOTE
    assert "144,060–149,816 KB" in IMAGE_MEMORY_NOTE
    assert "144,072–144,200 KB" in IMAGE_MEMORY_NOTE
    assert "149,952–150,108 KB" in IMAGE_MEMORY_NOTE
    assert "pixel content" in IMAGE_MEMORY_NOTE
    assert "hosted decoder" in IMAGE_MEMORY_NOTE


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

    exact_side = load_rgb_bytes(_zero_rgb_png(MAX_IMAGE_SIDE, 1))
    assert exact_side.shape == (1, MAX_IMAGE_SIDE, 3)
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
    assert inflate_capped(zlib.compress(b"A" * 32)) == b"A" * 32
    assert gzip_decompress_capped(gzip.compress(b"E" * 32)) == b"E" * 32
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
    # 1024×1024 still fills the decompression pipe. A 400×400 picture stalled
    # before output was read while input was written. 2000×2000 is over the
    # 2,000,000 pixel budget and is refused before inflate.
    png = list(_zero_rgb_png(1024, 1024))
    script = f"""
import {{ decodePng }} from {json.dumps(str(OVERLAY))};
const timer = setTimeout(() => {{
  process.stderr.write("deadlock");
  process.exit(2);
}}, 8000);
const out = await decodePng(Uint8Array.from({json.dumps(png)}));
clearTimeout(timer);
if (out.w !== 1024 || out.h !== 1024) {{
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


def _hwm_kb(args: list[str], *, timeout: float = 30) -> int:
    proc = subprocess.run(args, capture_output=True, text=True, timeout=timeout, check=False)
    assert proc.returncode == 0, proc.stderr
    return int(proc.stdout.strip().splitlines()[-1])


def test_full_budget_peak_fits_worker_limit(tmp_path: Path) -> None:
    """2000×1000 is exactly the pixel budget. One more pixel is refused.

    Replacing > with >= would refuse this picture. Removing the pixel check
    would decode the 2001-wide picture.
    """
    assert 2000 * 1000 == MAX_IMAGE_PIXELS
    exact = tmp_path / "exact.png"
    exact.write_bytes(_zero_rgb_png(2000, 1000))
    load_script = (
        "import sys\n"
        "from spectrallock.engine import load_rgb_bytes\n"
        "rgb = load_rgb_bytes(open(sys.argv[1], 'rb').read())\n"
        "assert rgb.shape == (1000, 2000, 3)\n"
        "print(open('/proc/self/status').read().split('VmHWM:')[1].split()[0])\n"
    )
    unredact_script = (
        "import sys\n"
        "from spectrallock.unredact import _load_any_rgb\n"
        "rgb = _load_any_rgb(open(sys.argv[1], 'rb').read())\n"
        "assert rgb is not None and rgb.shape == (1000, 2000, 3)\n"
        "print(open('/proc/self/status').read().split('VmHWM:')[1].split()[0])\n"
    )
    load_kb = _hwm_kb([sys.executable, "-c", load_script, str(exact)])
    unredact_kb = _hwm_kb([sys.executable, "-c", unredact_script, str(exact)])
    # Measured 145,116 KB and 145,120 KB. The ceiling stays well under the old 2 GB peak.
    assert load_kb <= 160 * 1024
    assert unredact_kb <= 160 * 1024
    node_script = f"""
import {{ readFileSync }} from "node:fs";
import {{ decodePng }} from {json.dumps(str(OVERLAY))};
const out = await decodePng(new Uint8Array(readFileSync(process.argv[1])));
if (out.w !== 2000 || out.h !== 1000) process.exit(3);
process.stdout.write(readFileSync("/proc/self/status","utf8").split("VmHWM:")[1].split("\\n")[0].trim().split(/\\s+/)[0]);
"""
    node = shutil.which("node")
    assert node
    node_kb = _hwm_kb([node, "--input-type=module", "-e", node_script, str(exact)])
    assert node_kb < 128 * 1024
    over = _zero_rgb_png(2001, 1000)
    with pytest.raises(ValueError, match="too big"):
        load_rgb_bytes(over)


def test_side_boundary_and_inflate_length_mutants() -> None:
    """Exact side and exact chunk fit must pass. One past either bound must fail."""
    exact = list(_zero_rgb_png(MAX_IMAGE_SIDE, 1))
    wide = list(_zero_rgb_png(MAX_IMAGE_SIDE + 1, 1))
    overlong = list(_png([
        (b"IHDR", _ihdr(1, 1)),
        (b"IDAT", zlib.compress(b"\x00" * 4096)),
    ]))
    valid = list(_zero_rgb_png(2, 2))
    short = valid[:-1]
    script = f"""
import {{ decodePng }} from {json.dumps(str(OVERLAY))};
async function messageOf(bytes) {{
  try {{
    const out = await decodePng(Uint8Array.from(bytes));
    return "decoded " + out.w + "x" + out.h;
  }} catch (err) {{
    return String(err && err.message || err);
  }}
}}
const exact = await messageOf({json.dumps(exact)});
const wide = await messageOf({json.dumps(wide)});
const overlong = await messageOf({json.dumps(overlong)});
const valid = await messageOf({json.dumps(valid)});
const short = await messageOf({json.dumps(short)});
process.stdout.write(JSON.stringify({{ exact, wide, overlong, valid, short }}));
"""
    proc = _run_node(script, timeout=15)
    assert proc.returncode == 0, proc.stderr
    body = json.loads(proc.stdout)
    assert body["exact"] == f"decoded {MAX_IMAGE_SIDE}x1"
    assert "too big" in body["wide"]
    assert "too big" in body["overlong"]
    assert body["valid"] == "decoded 2x2"
    assert "exceeds the buffer" in body["short"]


def test_inflate_cap_stops_before_the_whole_member(tmp_path: Path) -> None:
    """A member larger than the cap must not be allocated in full.

    Dropping max_length still raises after the whole member exists, so the
    peak is what kills that change.
    """
    raw = bytes(48 * 1024 * 1024)
    path = tmp_path / "bomb.zlib"
    path.write_bytes(zlib.compress(raw, 1))
    del raw
    script = (
        "from spectrallock.engine import InflateCapExceeded, inflate_capped\n"
        "data = open(%r, 'rb').read()\n"
        "try:\n"
        "    inflate_capped(data)\n"
        "    print('returned')\n"
        "except InflateCapExceeded:\n"
        "    print('capped')\n"
        "print(open('/proc/self/status').read().split('VmHWM:')[1].split()[0])\n"
    ) % str(path)
    proc = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=30)
    assert proc.returncode == 0, proc.stderr
    lines = proc.stdout.strip().splitlines()
    assert lines[0] == "capped"
    # Capped output is 16 MiB plus the interpreter. The full 48 MiB member is not.
    assert int(lines[1]) < 80 * 1024


def test_gzip_bomb_is_capped(monkeypatch, tmp_path: Path) -> None:
    small = gzip.compress(b"hello")
    opened = scan_archive(small, filename="note.gz", kind="gz")
    assert opened["inner"] == b"hello"
    monkeypatch.setattr("spectrallock.engine.MAX_INFLATE_BYTES", 32)
    bomb = gzip.compress(b"D" * 200)
    capped = scan_archive(bomb, filename="bomb.gz", kind="gz")
    assert capped.get("inflate_capped") is True
    assert "inner" not in capped
    assert "D" * 50 not in json.dumps(capped)

    raw = bytes(48 * 1024 * 1024)
    path = tmp_path / "bomb.gz"
    path.write_bytes(gzip.compress(raw, compresslevel=1))
    del raw
    script = (
        "from spectrallock.recover.scan import scan_archive\n"
        "data = open(%r, 'rb').read()\n"
        "out = scan_archive(data, filename='bomb.gz', kind='gz')\n"
        "print('capped' if out.get('inflate_capped') else 'open')\n"
        "print(open('/proc/self/status').read().split('VmHWM:')[1].split()[0])\n"
    ) % str(path)
    proc = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, proc.stderr
    lines = proc.stdout.strip().splitlines()
    assert lines[0] == "capped"
    assert int(lines[1]) < 80 * 1024


def test_inflate_cap_handlers_do_not_raise(monkeypatch) -> None:
    """The three except InflateCapExceeded sites must swallow the cap.

    Removing any of them lets the exception escape.
    """
    monkeypatch.setattr("spectrallock.engine.MAX_INFLATE_BYTES", 32)
    bomb = zlib.compress(b"A" * 80)
    body = b"/Filter /FlateDecode\nstream\n" + bomb + b"\nendstream"
    stream, filt = unredact_stream_payload(body)
    assert stream is None and filt == "FlateDecode"
    stream, filt, offset = pdf_stream_payload(body)
    assert stream is None and filt == "FlateDecode" and offset is not None
    found = locate_png_chunks(_ztxt_png(b"B" * 80))
    values = [hit.get("value", "") for hit in found["metadata_hits"]]
    assert any("inflate cap" in value for value in values)
    assert not any("B" * 40 in value for value in values)
    small = zlib.compress(b"hi")
    small_body = b"/Filter /FlateDecode\nstream\n" + small + b"\nendstream"
    stream, _filt = unredact_stream_payload(small_body)
    assert stream == b"hi"
    stream, _filt, _offset = pdf_stream_payload(small_body)
    assert stream == b"hi"


def test_inflate_bytes_bomb_is_capped(tmp_path: Path) -> None:
    raw = bytes(17 * 1024 * 1024)
    path = tmp_path / "bomb.zlib"
    path.write_bytes(zlib.compress(raw, 1))
    del raw
    script = f"""
import {{ readFileSync }} from "node:fs";
import {{ inflateBytes }} from {json.dumps(str(OVERLAY))};
const timer = setTimeout(() => {{
  process.stderr.write("timeout");
  process.exit(2);
}}, 8000);
try {{
  const out = await inflateBytes(new Uint8Array(readFileSync(process.argv[1])));
  clearTimeout(timer);
  process.stderr.write("len " + (out ? out.length : "null"));
  process.exit(3);
}} catch (err) {{
  clearTimeout(timer);
  const message = String(err && err.message || err);
  if (!message.includes("too big")) {{
    process.stderr.write(message);
    process.exit(4);
  }}
}}
process.stdout.write("capped");
"""
    node = shutil.which("node")
    assert node
    proc = subprocess.run(
        [node, "--input-type=module", "-e", script, str(path)],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "capped"


def _pdf_with_payload(payload: bytes) -> bytes:
    obj = (
        b"1 0 obj\n<< /Filter /FlateDecode /Length "
        + str(len(payload)).encode()
        + b" >>\nstream\n"
        + payload
        + b"\nendstream\nendobj\n"
    )
    return b"%PDF-1.4\n" + obj + b"trailer\n<< >>\nstartxref\n0\n%%EOF\n"


def _xorshift(seed: int, n: int) -> bytes:
    x = (seed * 0x9E3779B1) & 0xFFFFFFFF
    out = bytearray(n)
    for j in range(n):
        x ^= (x << 13) & 0xFFFFFFFF
        x ^= x >> 17
        x ^= (x << 5) & 0xFFFFFFFF
        out[j] = x & 0xFF
    return bytes(out)


def _pdf_flate_streams(count: int, payload_len: int) -> bytes:
    parts = [b"%PDF-1.4\n"]
    offsets = []
    for i in range(1, count + 1):
        comp = zlib.compress(_xorshift(i, payload_len), 9)
        offsets.append(sum(len(p) for p in parts))
        parts.append(
            f"{i} 0 obj\n<< /Filter /FlateDecode /Length {len(comp)} >>\nstream\n".encode()
            + comp
            + b"\nendstream\nendobj\n"
        )
    xref_at = sum(len(p) for p in parts)
    xref = [f"xref\n0 {count + 1}\n", "0000000000 65535 f \n"]
    for off in offsets:
        xref.append(f"{off:010d} 00000 n \n")
    parts.append("".join(xref).encode())
    parts.append(
        f"trailer\n<< /Size {count + 1} >>\nstartxref\n{xref_at}\n%%EOF\n".encode()
    )
    return b"".join(parts)


def _pdf_of_length(n: int) -> bytes:
    core = b"%PDF-1.4\n1 0 obj\n<< >>\nendobj\ntrailer\n<< >>\nstartxref\n0\n%%EOF\n"
    assert n >= len(core)
    pad = n - len(core)
    return core + b"%" + (b"A" * (pad - 1))


def _unredact_pdf(path: Path, *, timeout: float, recover: bool = False) -> dict:
    script = f"""
import {{ readFileSync }} from "node:fs";
import {{ unredactFromB64, recoverFromB64, pdfHistoryOverBudget, MAX_PDF_HISTORY_BYTES, PDF_HISTORY_WRAPPER_SLACK, PDF_HISTORY_TOO_BIG, REFUSE_HISTORY, MAX_IMAGE_PIXELS, MAX_IMAGE_SIDE, MAX_INFLATE_BYTES }} from {json.dumps(str(OVERLAY))};
if (MAX_PDF_HISTORY_BYTES !== 2097152) throw new Error("budget " + MAX_PDF_HISTORY_BYTES);
if (PDF_HISTORY_WRAPPER_SLACK !== 65536) throw new Error("slack " + PDF_HISTORY_WRAPPER_SLACK);
if (MAX_IMAGE_PIXELS !== 2000000 || MAX_IMAGE_SIDE !== 16384 || MAX_INFLATE_BYTES !== 16777216) {{
  throw new Error("caps moved");
}}
const u8 = new Uint8Array(readFileSync(process.argv[1]));
const budget = pdfHistoryOverBudget(u8);
const b64 = Buffer.from(u8).toString("base64");
const out = await unredactFromB64(b64, {{ op: "locate" }});
let recovered = {{ refuse_code: "", note: "" }};
if ({"true" if recover else "false"}) {{
  recovered = await recoverFromB64(b64, {{ op: "locate", filename: "page.pdf" }});
}}
const hwm = readFileSync("/proc/self/status", "utf8").split("VmHWM:")[1].split("\\n")[0].trim().split(/\\s+/)[0];
process.stdout.write(JSON.stringify({{
  budget,
  error: out.error || "",
  refuse: out.refuse_code || "",
  objects: out.pdf_object_count || 0,
  recover: recovered.refuse_code || "",
  recover_note: recovered.note || "",
  b64: b64.length,
  hwm: Number(hwm),
  message: PDF_HISTORY_TOO_BIG,
  code: REFUSE_HISTORY,
}}));
"""
    node = shutil.which("node")
    assert node
    proc = subprocess.run(
        [node, "--no-warnings", "--input-type=module", "-e", script, str(path)],
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)


def test_pdf_history_aggregate_budget_boundary(tmp_path: Path) -> None:
    """Stream-payload sum at the cap is parsed. One more byte is refused.

    Replacing > with >= refuses the exact sum. Removing the sum check parses
    the over-budget file. The 16 MiB inflate cap and the pixel caps stay put.
    """
    cap = 2 * 1024 * 1024
    slack = 64 * 1024
    exact = tmp_path / "exact.pdf"
    exact.write_bytes(_pdf_with_payload(b"\x01" * cap))
    over = tmp_path / "over.pdf"
    over.write_bytes(_pdf_with_payload(b"\x01" * (cap + 1)))
    wide = tmp_path / "wide.pdf"
    wide.write_bytes(_pdf_of_length(cap + slack))
    wider = tmp_path / "wider.pdf"
    wider.write_bytes(_pdf_of_length(cap + slack + 1))
    bomb = tmp_path / "bomb.pdf"
    bomb.write_bytes(_pdf_with_payload(b"\x01" * (8 * 1024 * 1024)))

    got = _unredact_pdf(exact, timeout=60)
    assert got["budget"]["over"] is False
    assert got["budget"]["total"] == cap
    assert got["budget"]["reason"] == ""
    assert got["error"] == ""
    assert got["refuse"] == ""
    assert got["objects"] >= 1
    assert got["hwm"] < 128 * 1024

    refused = _unredact_pdf(over, timeout=30, recover=True)
    assert refused["budget"]["over"] is True
    assert refused["budget"]["reason"] == "stream-sum"
    assert refused["budget"]["total"] == cap + 1
    assert refused["error"] == refused["message"]
    assert refused["message"] == "That PDF history is too big to open safely."
    assert refused["refuse"] == "SL-UNREDACT-LIMIT"
    assert refused["code"] == "SL-UNREDACT-LIMIT"
    assert refused["recover"] == "SL-RECOVER-LIMIT"
    assert refused["recover_note"] == refused["message"]
    assert "picture" not in refused["error"]

    fit = _unredact_pdf(wide, timeout=60)
    assert fit["budget"]["over"] is False
    assert fit["budget"]["reason"] == ""
    assert fit["error"] == ""
    assert fit["hwm"] < 128 * 1024

    length_refused = _unredact_pdf(wider, timeout=30, recover=True)
    assert length_refused["budget"]["over"] is True
    assert length_refused["budget"]["reason"] == "pdf-length"
    assert length_refused["refuse"] == "SL-UNREDACT-LIMIT"
    assert length_refused["hwm"] < 110 * 1024

    huge = _unredact_pdf(bomb, timeout=30, recover=True)
    assert huge["budget"]["over"] is True
    assert huge["refuse"] == "SL-UNREDACT-LIMIT"
    # A parsed 4 MiB stream measured about 138 MB. Refusal must stay under that.
    assert huge["hwm"] < 120 * 1024


def test_many_flate_streams_stay_inside_isolate(tmp_path: Path) -> None:
    """60 and 90 incompressible Flate streams under the route's base64 cap.

    These are the shapes that peaked near 162 MB and 211 MB before the
    aggregate bound and the Latin-1 copy fix. Accepted input stays under
    the 128 MB isolate.
    """
    peaks = {}
    for count in (60, 90):
        raw = _pdf_flate_streams(count, 16280)
        path = tmp_path / f"n{count}.pdf"
        path.write_bytes(raw)
        b64_len = len(base64.b64encode(raw))
        assert b64_len < 2_000_000
        got = _unredact_pdf(path, timeout=60)
        assert got["budget"]["over"] is False
        assert got["budget"]["count"] == count
        assert got["budget"]["total"] <= 2 * 1024 * 1024
        assert got["error"] == ""
        assert got["objects"] == count
        assert got["hwm"] < 128 * 1024
        peaks[count] = got["hwm"]
    assert peaks[90] > peaks[60]


def _text_objects(count: int) -> bytes:
    parts = [b"%PDF-1.4\n"]
    for i in range(1, count + 1):
        parts.append(f"{i} 0 obj\n(Hello {i})\nendobj\n".encode())
    parts.append(b"trailer\n<<>>\nstartxref\n0\n%%EOF\n")
    return b"".join(parts)


def _pad_objects(count: int, target: int) -> bytes:
    raw = _text_objects(count)
    trailer = b"trailer\n<<>>\nstartxref\n0\n%%EOF\n"
    assert raw.endswith(trailer)
    head = raw[: -len(trailer)]
    gap = target - len(head) - len(trailer)
    assert gap >= 1
    return head + b"%" + (b"A" * (gap - 1)) + trailer


def test_object_count_twin_and_stream_delimiters(tmp_path: Path) -> None:
    """Object count and twin_b64 are bounded before the copies that blow the isolate.

    6,000 text objects is still parsed. One more object is refused. A
    1,500,000-byte PDF of many small objects is refused on the route.
    twin_b64 over 2,000,000 characters is refused before decode.
    """
    cap = 6000
    exact = tmp_path / "obj-exact.pdf"
    exact.write_bytes(_text_objects(cap))
    over = tmp_path / "obj-over.pdf"
    over.write_bytes(_text_objects(cap + 1))
    many = tmp_path / "obj-route.pdf"
    many.write_bytes(_pad_objects(26053, 1_500_000))
    index = ROOT / "workers" / "download-tracker" / "src" / "index.js"
    script = f"""
import {{ readFileSync }} from "node:fs";
import worker from {json.dumps(str(index))};
import {{
  countPdfObjects, pdfHistoryStreamBytes, pdfHistoryOverBudget,
  unredactFromB64, recoverFromB64,
  MAX_PDF_OBJECTS, MAX_HOSTED_B64_CHARS, MAX_PDF_HISTORY_BYTES,
}} from {json.dumps(str(OVERLAY))};
if (MAX_PDF_OBJECTS !== 6000) throw new Error("objects " + MAX_PDF_OBJECTS);
if (MAX_HOSTED_B64_CHARS !== 2000000) throw new Error("b64 cap " + MAX_HOSTED_B64_CHARS);
if (MAX_PDF_HISTORY_BYTES !== 2097152) throw new Error("bytes " + MAX_PDF_HISTORY_BYTES);

function hwm() {{
  return Number(readFileSync("/proc/self/status", "utf8").split("VmHWM:")[1].split("\\n")[0].trim().split(/\\s+/)[0]);
}}
function load(path) {{
  return new Uint8Array(readFileSync(path));
}}
const enc = new TextEncoder();
const lf = pdfHistoryStreamBytes(enc.encode("%PDF-1.4\\n1 0 obj\\n<<>>\\nstream\\nABCD\\nendstream\\nendobj\\n%%EOF\\n"));
const cr = pdfHistoryStreamBytes(enc.encode("%PDF-1.4\\n1 0 obj\\n<<>>\\nstream\\rABCD\\rendstream\\nendobj\\n%%EOF\\n"));
const sp = pdfHistoryStreamBytes(enc.encode("%PDF-1.4\\n1 0 obj\\n<<>>\\nstream ABCDendstream\\nendobj\\n%%EOF\\n"));
if (lf.total !== 4 || cr.total !== 4 || sp.total !== 4) {{
  throw new Error("delimiters " + JSON.stringify({{ lf, cr, sp }}));
}}

const exactU8 = load(process.argv[1]);
const overU8 = load(process.argv[2]);
const manyU8 = load(process.argv[3]);
if (countPdfObjects(exactU8) !== 6000) throw new Error("exact count " + countPdfObjects(exactU8));
if (countPdfObjects(overU8) !== 6001) throw new Error("over count " + countPdfObjects(overU8));
const exactBudget = pdfHistoryOverBudget(exactU8);
const overBudget = pdfHistoryOverBudget(overU8);
const manyBudget = pdfHistoryOverBudget(manyU8);
const exactB64 = Buffer.from(exactU8).toString("base64");
const exactOut = await unredactFromB64(exactB64, {{ op: "locate" }});
const directHwm = hwm();
const overB64 = Buffer.from(overU8).toString("base64");
const overOut = await unredactFromB64(overB64, {{ op: "locate" }});
const overRec = await recoverFromB64(overB64, {{ op: "locate", filename: "many.pdf" }});

async function post(route, body) {{
  const res = await worker.fetch(new Request("https://spectrallock.test" + route, {{
    method: "POST",
    headers: {{ "Content-Type": "application/json", "User-Agent": "Mozilla/5.0" }},
    body: JSON.stringify(body),
  }}), {{}});
  const text = await res.text();
  let data = null;
  try {{ data = JSON.parse(text); }} catch {{ data = null; }}
  return {{ status: res.status, data, hwm: hwm() }};
}}
const manyB64 = Buffer.from(manyU8).toString("base64");
if (manyB64.length !== 2000000) throw new Error("b64 " + manyB64.length);
const routeUn = await post("/v1/unredact", {{ b64: manyB64, op: "locate" }});
const routeRec = await post("/v1/recover", {{ b64: manyB64, op: "locate", filename: "many.pdf" }});
const directMany = await unredactFromB64(manyB64, {{ op: "locate" }});
const directManyHwm = hwm();

const tiny = Buffer.from("%PDF-1.4\\n1 0 obj\\n<<>>\\nendobj\\n%%EOF\\n").toString("base64");
const atCap = "A".repeat(2000000);
const overCap = "A".repeat(2000001);
const twinOk = await post("/v1/unredact", {{ b64: tiny, twin_b64: atCap, op: "locate" }});
const twinOver = await post("/v1/unredact", {{ b64: tiny, twin_b64: overCap, op: "locate" }});
const twinRecover = await post("/v1/recover", {{ b64: tiny, twin_b64: overCap, op: "locate", filename: "a.pdf" }});
const directTwin = await unredactFromB64(tiny, {{ op: "locate", twin_b64: overCap }});

process.stdout.write(JSON.stringify({{
  exactBudget, overBudget, manyBudget,
  exactError: exactOut.error || "",
  exactObjects: exactOut.pdf_object_count || 0,
  directHwm,
  overError: overOut.error || "",
  overRefuse: overOut.refuse_code || "",
  overRecover: overRec.refuse_code || "",
  overRecoverError: overRec.error || "",
  routeUn, routeRec,
  directManyError: directMany.error || "",
  directManyRefuse: directMany.refuse_code || "",
  directManyHwm,
  twinOk: twinOk.status,
  twinOver: twinOver.status,
  twinOverError: (twinOver.data && twinOver.data.error) || "",
  twinRecover: twinRecover.status,
  directTwinError: directTwin.error || "",
}}));
"""
    node = shutil.which("node")
    assert node
    proc = subprocess.run(
        [node, "--no-warnings", "--input-type=module", "-e", script, str(exact), str(over), str(many)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    got = json.loads(proc.stdout)
    assert got["exactBudget"]["over"] is False
    assert got["exactBudget"]["objects"] == cap
    assert got["exactError"] == ""
    assert got["exactObjects"] == cap
    assert got["directHwm"] < 128 * 1024
    assert got["overBudget"]["over"] is True
    assert got["overBudget"]["reason"] == "object-count"
    assert got["overBudget"]["objects"] == cap + 1
    assert got["overError"] == "That PDF history is too big to open safely."
    assert got["overRefuse"] == "SL-UNREDACT-LIMIT"
    assert got["overRecover"] == "SL-RECOVER-LIMIT"
    assert got["overRecoverError"] == "That PDF history is too big to open safely."
    assert got["manyBudget"]["reason"] == "object-count"
    assert len(many.read_bytes()) == 1_500_000
    assert got["routeUn"]["status"] == 413
    assert got["routeUn"]["hwm"] < 128 * 1024
    assert got["routeRec"]["status"] == 413
    assert got["routeRec"]["hwm"] < 128 * 1024
    assert got["directManyRefuse"] == "SL-UNREDACT-LIMIT"
    assert got["directManyHwm"] < 128 * 1024
    assert got["twinOk"] != 413
    assert got["twinOver"] == 413
    assert got["twinOverError"] == "payload too large for hosted preview"
    assert got["twinRecover"] == 413
    assert got["directTwinError"] == "payload too large for hosted preview"
    eight = tmp_path / "twin-8mib.bin"
    eight.write_bytes(b"\x01" * (8 * 1024 * 1024))
    eight_script = f"""
import {{ readFileSync }} from "node:fs";
import worker from {json.dumps(str(index))};
function hwm() {{
  return Number(readFileSync("/proc/self/status", "utf8").split("VmHWM:")[1].split("\\n")[0].trim().split(/\\s+/)[0]);
}}
const tiny = Buffer.from("%PDF-1.4\\n1 0 obj\\n<<>>\\nendobj\\n%%EOF\\n").toString("base64");
const twin = readFileSync(process.argv[1]).toString("base64");
const res = await worker.fetch(new Request("https://spectrallock.test/v1/unredact", {{
  method: "POST",
  headers: {{ "Content-Type": "application/json", "User-Agent": "Mozilla/5.0" }},
  body: JSON.stringify({{ b64: tiny, twin_b64: twin, op: "locate" }}),
}}), {{}});
const text = await res.text();
process.stdout.write(JSON.stringify({{ status: res.status, hwm: hwm(), error: JSON.parse(text).error }}));
"""
    proc = subprocess.run(
        [node, "--no-warnings", "--input-type=module", "-e", eight_script, str(eight)],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    eight_got = json.loads(proc.stdout)
    assert eight_got["status"] == 413
    assert eight_got["error"] == "payload too large for hosted preview"
    assert eight_got["hwm"] < 128 * 1024
