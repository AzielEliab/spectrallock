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
  if (!message.includes("too big") || !message.includes("PDF stream")) {{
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

    4,000 text objects is still parsed. One more object is refused. A
    1,500,000-byte PDF of many small objects is refused on the route.
    twin_b64 over 2,000,000 characters is refused before decode.
    """
    cap = 4000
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
if (MAX_PDF_OBJECTS !== 4000) throw new Error("objects " + MAX_PDF_OBJECTS);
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
if (countPdfObjects(exactU8) !== 4000) throw new Error("exact count " + countPdfObjects(exactU8));
if (countPdfObjects(overU8) !== 4001) throw new Error("over count " + countPdfObjects(overU8));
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


def _page_objects(count: int) -> bytes:
    parts = [b"%PDF-1.4\n"]
    body = "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 1 0 R >>"
    for i in range(1, count + 1):
        parts.append(f"{i} 0 obj\n{body}\nendobj\n".encode())
    parts.append(b"trailer\n<<>>\nstartxref\n0\n%%EOF\n")
    return b"".join(parts)


def _small_streams(count: int) -> bytes:
    parts = [b"%PDF-1.4\n"]
    for i in range(1, count + 1):
        parts.append(f"{i} 0 obj\n<< /Length 1 >>\nstream\n.\nendstream\nendobj\n".encode())
    parts.append(b"trailer\n<<>>\nstartxref\n0\n%%EOF\n")
    return b"".join(parts)


def _incremental(revs: int) -> bytes:
    blobs = [b"%PDF-1.4\n"]
    objects: dict[int, int] = {}

    def emit(num: int, body: str) -> None:
        objects[num] = sum(len(part) for part in blobs)
        blobs.append(f"{num} 0 obj\n{body}\nendobj\n".encode())

    def xref(prev: int | None = None) -> int:
        at = sum(len(part) for part in blobs)
        max_id = max(objects)
        lines = [f"xref\n0 {max_id + 1}\n", "0000000000 65535 f \n"]
        for i in range(1, max_id + 1):
            lines.append(f"{objects.get(i, 0):010d} 00000 n \n")
        tail = f"trailer\n<< /Size {max_id + 1} /Root 1 0 R"
        if prev is not None:
            tail += f" /Prev {prev}"
        tail += " >>\n"
        blobs.append("".join(lines).encode())
        blobs.append(tail.encode())
        blobs.append(f"startxref\n{at}\n%%EOF\n".encode())
        return at

    emit(1, "<< /Type /Catalog /Pages 2 0 R >>")
    emit(2, "<< /Type /Pages /Kids [3 0 R] /Count 1 >>")
    emit(3, "<< /Type /Page /Parent 2 0 R /Contents 4 0 R >>")
    emit(4, "<< /Length 8 >>\nstream\nBT (v0) Tj ET\nendstream")
    prev = xref()
    for rev in range(1, revs):
        text = f"BT (rev {rev}) Tj ET"
        emit(4, f"<< /Length {len(text)} >>\nstream\n{text}\nendstream")
        emit(3, "<< /Type /Page /Parent 2 0 R /Contents 4 0 R >>")
        prev = xref(prev)
    return b"".join(blobs)


def _objstm(members: int) -> bytes:
    bodies = []
    header = []
    offset = 0
    member = b"<<"
    for i in range(1, members + 1):
        header.append(f"{i} {offset}")
        bodies.append(member)
        offset += len(member)
    head = (" ".join(header) + " ").encode()
    stream = head + b"".join(bodies)
    obj = (
        f"1 0 obj\n<< /Type /ObjStm /N {members} /First {len(head)} >>\nstream\n".encode()
        + stream
        + b"\nendstream\nendobj\n"
    )
    return b"%PDF-1.4\n" + obj + b"trailer\n<<>>\nstartxref\n0\n%%EOF\n"


def test_page_revision_objstm_and_chunked_body(tmp_path: Path) -> None:
    """Heavy pages, revisions, ObjStm members, and chunked bodies stay in budget.

    3,000 /Type /Page objects are still opened. 4,000 are refused. 80
    revisions are still opened. 200 are refused before the graph is built.
    An uncompressed ObjStm's /N members count toward the object budget.
    A chunked body stops once it passes the byte cap, and a declared
    Content-Length over that cap is refused before the stream is read.
    """
    pages_ok = tmp_path / "pages-3000.pdf"
    pages_ok.write_bytes(_page_objects(3000))
    pages_over = tmp_path / "pages-4000.pdf"
    pages_over.write_bytes(_page_objects(4000))
    rev_ok = tmp_path / "rev-80.pdf"
    rev_ok.write_bytes(_incremental(80))
    rev_over = tmp_path / "rev-200.pdf"
    rev_over.write_bytes(_incremental(200))
    streams = tmp_path / "streams-5248.pdf"
    streams.write_bytes(_small_streams(5248))
    objstm = tmp_path / "objstm-20000.pdf"
    objstm.write_bytes(_objstm(20000))
    index = ROOT / "workers" / "download-tracker" / "src" / "index.js"
    node = shutil.which("node")
    assert node

    def run_case(mode: str, path: Path) -> dict:
        case = f"""
import {{ readFileSync }} from "node:fs";
import worker from {json.dumps(str(index))};
import {{ pdfHistoryOverBudget, recoverFromB64 }} from {json.dumps(str(OVERLAY))};
function hwm() {{
  return Number(readFileSync("/proc/self/status", "utf8").split("VmHWM:")[1].split("\\n")[0].trim().split(/\\s+/)[0]);
}}
const bytes = new Uint8Array(readFileSync(process.argv[1]));
const budget = pdfHistoryOverBudget(bytes);
const mode = process.argv[2];
let status = 0;
let refuse = "";
let limitation = false;
let stop = false;
if (mode === "budget") {{
  process.stdout.write(JSON.stringify({{ budget, hwm: hwm() }}));
}} else if (mode === "twin") {{
  const tiny = Buffer.from("%PDF-1.4\\n1 0 obj\\n<<>>\\nendobj\\n%%EOF\\n").toString("base64");
  const res = await worker.fetch(new Request("https://spectrallock.test/v1/unredact", {{
    method: "POST",
    headers: {{ "Content-Type": "application/json", "User-Agent": "Mozilla/5.0" }},
    body: JSON.stringify({{ b64: tiny, twin_b64: "A".repeat(2000001), op: "locate" }}),
  }}), {{}});
  const data = JSON.parse(await res.text());
  const direct = await recoverFromB64(tiny, {{ op: "locate", filename: "a.pdf", twin: "A".repeat(2000001) }});
  process.stdout.write(JSON.stringify({{
    status: res.status,
    limitation: typeof data.limitation === "string",
    stop: !!data.stop,
    directError: direct.error || "",
    directRefuse: direct.refuse_code || "",
    hwm: hwm(),
  }}));
}} else {{
  const b64 = Buffer.from(bytes).toString("base64");
  const res = await worker.fetch(new Request("https://spectrallock.test" + mode, {{
    method: "POST",
    headers: {{ "Content-Type": "application/json", "User-Agent": "Mozilla/5.0" }},
    body: JSON.stringify({{ b64, op: "locate", filename: "page.pdf" }}),
  }}), {{}});
  const data = JSON.parse(await res.text());
  process.stdout.write(JSON.stringify({{
    budget, status: res.status, refuse: data.refuse_code || "", hwm: hwm(),
  }}));
}}
"""
        proc = subprocess.run(
            [node, "--no-warnings", "--input-type=module", "-e", case, str(path), mode],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        assert proc.returncode == 0, proc.stderr
        return json.loads(proc.stdout)

    page_un = run_case("/v1/unredact", pages_ok)
    page_rec = run_case("/v1/recover", pages_ok)
    page_no = run_case("/v1/unredact", pages_over)
    rev_un = run_case("/v1/unredact", rev_ok)
    rev_lift = run_case("/v1/lift", rev_ok)
    rev_loc = run_case("/v1/redact-locate", rev_ok)
    rev_no = run_case("/v1/unredact", rev_over)
    stream_no = run_case("/v1/unredact", streams)
    stm_no = run_case("/v1/unredact", objstm)
    twin = run_case("twin", pages_ok)
    assert page_un["budget"]["over"] is False
    assert page_un["budget"]["pages"] == 3000
    assert page_un["status"] == 200
    assert page_un["hwm"] < 128 * 1024
    assert page_rec["status"] == 200
    assert page_rec["hwm"] < 128 * 1024
    assert page_no["budget"]["reason"] == "page-count"
    assert page_no["status"] == 413
    assert page_no["hwm"] < 128 * 1024
    assert rev_un["budget"]["revisions"] == 80
    assert rev_un["status"] == 200
    assert rev_un["hwm"] < 128 * 1024
    assert rev_lift["status"] == 200
    assert rev_lift["hwm"] < 128 * 1024
    assert rev_loc["status"] == 200
    assert rev_loc["hwm"] < 128 * 1024
    assert rev_no["budget"]["reason"] == "revision-count"
    assert rev_no["status"] == 413
    assert rev_no["hwm"] < 128 * 1024
    assert stream_no["budget"]["reason"] in {"stream-count", "object-count"}
    assert stream_no["status"] == 413
    assert stream_no["hwm"] < 128 * 1024
    assert stm_no["budget"]["reason"] == "objstm"
    assert stm_no["budget"]["members"] == 20000
    assert stm_no["status"] == 413
    assert stm_no["hwm"] < 128 * 1024
    assert twin["status"] == 413
    assert twin["limitation"] is True
    assert twin["stop"] is False
    assert twin["directError"] == "payload too large for hosted preview"
    assert twin["directRefuse"] == "SL-RECOVER-LIMIT"

    chunk_script = f"""
import worker from {json.dumps(str(index))};
let pulls = 0;
const chunk = new Uint8Array(1024 * 1024);
const stream = new ReadableStream({{
  pull(controller) {{
    pulls += 1;
    if (pulls > 40) {{ controller.close(); return; }}
    controller.enqueue(chunk);
  }},
}});
const res = await worker.fetch(new Request("https://spectrallock.test/v1/unredact", {{
  method: "POST",
  headers: {{ "Content-Type": "application/json", "User-Agent": "Mozilla/5.0" }},
  body: stream,
  duplex: "half",
}}), {{}});
const text = await res.text();
const data = JSON.parse(text);
const hwm = Number((await import("node:fs")).readFileSync("/proc/self/status", "utf8").split("VmHWM:")[1].split("\\n")[0].trim().split(/\\s+/)[0]);
if (pulls > 8) throw new Error("read the whole chunked body: " + pulls);
if (res.status !== 413) throw new Error("status " + res.status + " " + text.slice(0, 120));
if (!data.limitation) throw new Error("missing limitation");
process.stdout.write(JSON.stringify({{ pulls, status: res.status, hwm }}));
"""
    proc = subprocess.run(
        [node, "--no-warnings", "--input-type=module", "-e", chunk_script],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    chunked = json.loads(proc.stdout)
    assert chunked["status"] == 413
    assert chunked["pulls"] <= 8
    assert chunked["hwm"] < 128 * 1024

    length_script = f"""
import worker from {json.dumps(str(index))};
let pulls = 0;
const chunk = new Uint8Array(1024 * 1024);
const stream = new ReadableStream({{
  pull(controller) {{
    pulls += 1;
    if (pulls > 20) {{ controller.close(); return; }}
    controller.enqueue(chunk);
  }},
}});
const res = await worker.fetch(new Request("https://spectrallock.test/v1/recover", {{
  method: "POST",
  headers: {{
    "Content-Type": "application/json",
    "Content-Length": "50000000",
    "User-Agent": "Mozilla/5.0",
  }},
  body: stream,
  duplex: "half",
}}), {{}});
const text = await res.text();
if (pulls > 1) throw new Error("content-length check read the body: " + pulls);
if (res.status !== 413) throw new Error("status " + res.status + " " + text.slice(0, 160));
process.stdout.write(JSON.stringify({{ pulls, status: res.status }}));
"""
    proc = subprocess.run(
        [node, "--no-warnings", "--input-type=module", "-e", length_script],
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    declared = json.loads(proc.stdout)
    assert declared["pulls"] <= 1
    assert declared["status"] == 413


def _pages_and_streams(pages: int, streams: int, pad: str = "") -> bytes:
    parts = [b"%PDF-1.4\n"]
    body = "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 1 0 R " + pad + ">>"
    for i in range(1, pages + 1):
        parts.append(f"{i} 0 obj\n{body}\nendobj\n".encode())
    for i in range(pages + 1, pages + streams + 1):
        parts.append(f"{i} 0 obj\n<< /Length 1 >>\nstream\n.\nendstream\nendobj\n".encode())
    parts.append(b"trailer\n<<>>\nstartxref\n0\n%%EOF\n")
    return b"".join(parts)


def _revs_of(revs: int, per: int, marker: bytes = b"%%EOF") -> bytes:
    parts = [b"%PDF-1.4\n"]
    num = 1
    for _rev in range(revs):
        for _k in range(per):
            parts.append(f"{num} 0 obj\n<< /Type /Page /Parent 2 0 R >>\nendobj\n".encode())
            num += 1
        parts.extend([b"trailer\n<<>>\nstartxref\n0\n", marker, b"\n"])
    return b"".join(parts)


def _long_revs(revs: int, text_len: int) -> bytes:
    blobs = [b"%PDF-1.4\n"]
    objects: dict[int, int] = {}

    def emit(num: int, body: str) -> None:
        objects[num] = sum(len(part) for part in blobs)
        blobs.append(f"{num} 0 obj\n{body}\nendobj\n".encode())

    def xref(prev: int | None = None) -> int:
        at = sum(len(part) for part in blobs)
        max_id = max(objects)
        lines = [f"xref\n0 {max_id + 1}\n", "0000000000 65535 f \n"]
        for i in range(1, max_id + 1):
            lines.append(f"{objects.get(i, 0):010d} 00000 n \n")
        tail = f"trailer\n<< /Size {max_id + 1} /Root 1 0 R"
        if prev is not None:
            tail += f" /Prev {prev}"
        tail += " >>\n"
        blobs.append("".join(lines).encode())
        blobs.append(tail.encode())
        blobs.append(f"startxref\n{at}\n%%EOF\n".encode())
        return at

    emit(1, "<< /Type /Catalog /Pages 2 0 R >>")
    emit(2, "<< /Type /Pages /Kids [3 0 R] /Count 1 >>")
    text = "A" * text_len
    emit(3, "<< /Type /Page /Parent 2 0 R /Contents 4 0 R >>")
    emit(4, f"<< /Length {len(text)} >>\nstream\n{text}\nendstream")
    prev = xref()
    for _rev in range(1, revs):
        emit(4, f"<< /Length {len(text)} >>\nstream\n{text}\nendstream")
        emit(3, "<< /Type /Page /Parent 2 0 R /Contents 4 0 R >>")
        prev = xref(prev)
    return b"".join(blobs)


def _xref_declared(rows: int, revs: int, materialize: int = 0) -> bytes:
    parts = [b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n"]
    row = b"0000000000 00000 n \n"
    for _rev in range(revs):
        chunk = [f"xref\n0 {rows}\n".encode()]
        chunk.extend([row] * materialize)
        chunk.append(b"trailer\n<< /Size 1 /Root 1 0 R >>\nstartxref\n0\n%%EOF\n")
        parts.append(b"".join(chunk))
    return b"".join(parts)


def _objstm_in_stream(members: int) -> bytes:
    decl = f"/Type /ObjStm /N {members} /First 0 "
    obj = f"1 0 obj\n<< /Length {len(decl)} >>\nstream\n{decl}\nendstream\nendobj\n".encode()
    return b"%PDF-1.4\n" + obj + b"trailer\n<<>>\nstartxref\n0\n%%EOF\n"


def _objstm_members(members: int) -> bytes:
    return _objstm(members)


def _xref_objects(count: int, marker: bytes = b"") -> bytes:
    parts = [b"%PDF-1.4\n"]
    for i in range(1, count + 1):
        parts.append(f"{i} 0 obj\n<< /Type /XRef /Size 1 >>\nendobj\n".encode())
    parts.append(b"trailer\n<<>>\nstartxref\n0\n")
    if marker:
        parts.extend([marker, b"\n"])
    return b"".join(parts)


def _contents_chain(depth: int) -> bytes:
    parts = [b"%PDF-1.4\n"]
    for i in range(1, depth + 1):
        nxt = i + 1 if i < depth else i
        kind = "/Type /Page /Parent 2 0 R " if i == 1 else ""
        parts.append(f"{i} 0 obj\n<< {kind}/Contents {nxt} 0 R >>\nendobj\n".encode())
    parts.append(b"trailer\n<<>>\nstartxref\n0\n%%EOF\n")
    return b"".join(parts)


def _font_refs(pages: int, refs: int) -> bytes:
    parts = [b"%PDF-1.4\n"]
    num = 1
    for _page in range(pages):
        body = ["<< /Type /Page /Parent 2 0 R /Resources << /Font << "]
        for _r in range(refs):
            body.append("/F 2 0 R ")
        body.append(">> >> >>")
        parts.append(f"{num} 0 obj\n{''.join(body)}\nendobj\n".encode())
        num += 1
    parts.append(b"trailer\n<<>>\nstartxref\n0\n%%EOF\n")
    return b"".join(parts)


def _walk_fanout(span: int) -> bytes:
    """One page points at one object. That object fans out through follow keys."""
    keys = ("Contents", "Resources", "XObject", "Font", "ToUnicode", "Annots", "Metadata", "PieceInfo")
    parts = [b"%PDF-1.4\n", b"1 0 obj\n<< /Type /Page /Parent 2 0 R /Contents 2 0 R >>\nendobj\n"]
    for i in range(2, span + 2):
        nxt = i + 1 if i < span + 1 else 2
        refs = " ".join(f"/{key} {nxt} 0 R" for key in keys)
        parts.append(f"{i} 0 obj\n<< {refs} >>\nendobj\n".encode())
    parts.append(b"trailer\n<<>>\nstartxref\n0\n%%EOF\n")
    return b"".join(parts)


def test_heavier_shapes_stay_under_isolate(tmp_path: Path) -> None:
    """Shapes under one cap and over the isolate are refused before the walk.

    2,000 pages plus 2,000 streams, padded pages, revisions times objects,
    ObjStm /N stored in the stream, classic xref row counts, /Type /XRef
    revisions, and a deep or wide reference walk all answer 413.
    """
    cases = {
        "pages-streams": _pages_and_streams(2000, 2000),
        "padded-pages": _pages_and_streams(3000, 0, pad="/PieceInfo (" + ("x" * 80) + ") "),
        "rev-pages": _revs_of(80, 37),
        "rev-8": _revs_of(80, 8),
        "rev-10": _revs_of(80, 10),
        "rev-75-8": _revs_of(75, 8),
        "long-revs": _long_revs(80, 4000),
        "rows-20k": _xref_declared(20000, 1, materialize=20000),
        "rows-70k": _xref_declared(70000, 80, materialize=8),
        "rows-70k-bytes": _xref_declared(70000, 1, materialize=70000),
        "objstm-stream": _objstm_in_stream(25000),
        "xref-3999": _xref_objects(3999),
        "xref-eof-lower": _xref_objects(200, b"%%eof"),
        "xref-eof-omit": _xref_objects(200),
        "fonts": _font_refs(100, 1000),
        "deep": _contents_chain(2960),
        "fanout": _walk_fanout(40),
        "fanout-wide": _walk_fanout(8) + (b"2 0 obj\n<< " + b" ".join(f"/Font {i} 0 R".encode() for i in range(3, 400)) + b" >>\nendobj\n"),
    }
    pins = {
        "eof-80": _revs_of(80, 1),
        "eof-81": _revs_of(81, 1),
        "classic-80": _incremental(80),
        "classic-81": _incremental(81),
        "pages-3000": _page_objects(3000),
        "pages-3001": _page_objects(3001),
        "objstm-3999": _objstm_members(3999),
        "objstm-4000": _objstm_members(4000),
        "xref-80": _xref_objects(80),
        "xref-81": _xref_objects(81),
    }
    index = ROOT / "workers" / "download-tracker" / "src" / "index.js"
    node = shutil.which("node")
    assert node
    reasons = {
        "pages-streams": "page-streams",
        "padded-pages": "page-bytes",
        "rev-pages": "revision-product",
        "rev-8": "revision-product",
        "rev-10": "revision-product",
        "rev-75-8": "revision-product",
        "long-revs": "revision-bytes",
        "rows-20k": "xref-rows",
        "rows-70k": "xref-rows",
        "rows-70k-bytes": "xref-rows",
        "objstm-stream": "objstm",
        "xref-3999": "revision-count",
        "xref-eof-lower": "revision-count",
        "xref-eof-omit": "revision-count",
        "fonts": "follow-refs",
        "deep": "contents-depth",
    }

    def run(path: Path, mode: str) -> dict:
        script = f"""
import {{ readFileSync }} from "node:fs";
import worker from {json.dumps(str(index))};
import {{ pdfHistoryOverBudget, locatePdfHistory }} from {json.dumps(str(OVERLAY))};
function hwm() {{
  return Number(readFileSync("/proc/self/status", "utf8").split("VmHWM:")[1].split("\\n")[0].trim().split(/\\s+/)[0]);
}}
const bytes = new Uint8Array(readFileSync(process.argv[1]));
const budget = pdfHistoryOverBudget(bytes);
const mode = process.argv[2];
if (mode === "budget") {{
  process.stdout.write(JSON.stringify({{ budget, hwm: hwm() }}));
}} else if (mode === "direct") {{
  let status = "ok";
  let refuse = "";
  try {{
    const hist = await locatePdfHistory(bytes);
    refuse = hist.refuse_code || "";
    if (!refuse) status = "parsed";
  }} catch (err) {{
    status = String(err && err.name || err);
    refuse = String(err && err.message || err);
  }}
  process.stdout.write(JSON.stringify({{ budget, status, refuse, hwm: hwm() }}));
}} else {{
  const b64 = Buffer.from(bytes).toString("base64");
  const res = await worker.fetch(new Request("https://spectrallock.test" + mode, {{
    method: "POST",
    headers: {{ "Content-Type": "application/json", "User-Agent": "Mozilla/5.0" }},
    body: JSON.stringify({{ b64, op: "locate", filename: "shape.pdf" }}),
  }}), {{}});
  const data = JSON.parse(await res.text());
  process.stdout.write(JSON.stringify({{
    budget, status: res.status, refuse: data.refuse_code || "", error: data.error || "", hwm: hwm(),
  }}));
}}
"""
        proc = subprocess.run(
            [node, "--no-warnings", "--input-type=module", "-e", script, str(path), mode],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        assert proc.returncode == 0, proc.stderr[-500:]
        return json.loads(proc.stdout)

    pin_dir = tmp_path / "pins"
    pin_dir.mkdir()
    for name, blob in pins.items():
        (pin_dir / f"{name}.pdf").write_bytes(blob)
    pin_script = f"""
import {{ readFileSync, readdirSync }} from "node:fs";
import {{ pdfHistoryOverBudget, MAX_PDF_OBJECTS, MAX_PDF_PAGES, MAX_PDF_STREAMS, MAX_PDF_REVISIONS, MAX_REV_OBJECT_PRODUCT, MAX_REV_BYTE_PRODUCT, MAX_XREF_ROWS, MAX_FOLLOW_REFS_PER_PAGE, MAX_FOLLOW_REFS, MAX_CONTENTS_DEPTH, MAX_PAGE_BODY_BYTES, MAX_PAGE_LITERAL_BYTES, MAX_PAGE_STREAM_SUM, PAGE_STREAM_BYTE_UNIT, MAX_ONE_REVISION_COPIES, MAX_EXPANDED_FOLLOW }} from {json.dumps(str(OVERLAY))};
const out = {{
  MAX_PDF_OBJECTS, MAX_PDF_PAGES, MAX_PDF_STREAMS, MAX_PDF_REVISIONS,
  MAX_REV_OBJECT_PRODUCT, MAX_REV_BYTE_PRODUCT, MAX_XREF_ROWS,
  MAX_FOLLOW_REFS_PER_PAGE, MAX_FOLLOW_REFS, MAX_CONTENTS_DEPTH, MAX_PAGE_BODY_BYTES,
  MAX_PAGE_LITERAL_BYTES, MAX_PAGE_STREAM_SUM, PAGE_STREAM_BYTE_UNIT, MAX_ONE_REVISION_COPIES, MAX_EXPANDED_FOLLOW,
}};
for (const name of readdirSync(process.argv[1])) {{
  const bytes = new Uint8Array(readFileSync(process.argv[1] + "/" + name));
  out[name] = pdfHistoryOverBudget(bytes);
}}
process.stdout.write(JSON.stringify(out));
"""
    pin_proc = subprocess.run(
        [node, "--no-warnings", "--input-type=module", "-e", pin_script, str(pin_dir)],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert pin_proc.returncode == 0, pin_proc.stderr[-500:]
    pinned = json.loads(pin_proc.stdout)
    assert pinned["MAX_PDF_OBJECTS"] == 4000
    assert pinned["MAX_PDF_PAGES"] == 3000
    assert pinned["MAX_PDF_STREAMS"] == 4000
    assert pinned["MAX_PDF_REVISIONS"] == 80
    assert pinned["MAX_REV_OBJECT_PRODUCT"] == 20000
    assert pinned["MAX_REV_BYTE_PRODUCT"] == 2_500_000
    assert pinned["MAX_XREF_ROWS"] == 4096
    assert pinned["MAX_FOLLOW_REFS_PER_PAGE"] == 128
    assert pinned["MAX_FOLLOW_REFS"] == 8192
    assert pinned["MAX_CONTENTS_DEPTH"] == 32
    assert pinned["MAX_PAGE_BODY_BYTES"] == 220 * 1024
    assert pinned["MAX_PAGE_LITERAL_BYTES"] == 4096
    assert pinned["MAX_PAGE_STREAM_SUM"] == 1500
    assert pinned["PAGE_STREAM_BYTE_UNIT"] == 4096
    assert pinned["MAX_ONE_REVISION_COPIES"] == 8
    assert pinned["MAX_EXPANDED_FOLLOW"] == 16384
    assert pinned["eof-80.pdf"]["over"] is False
    assert pinned["eof-80.pdf"]["revisions"] == 80
    assert pinned["eof-81.pdf"]["reason"] == "revision-count"
    assert pinned["classic-80.pdf"]["over"] is False
    assert pinned["classic-80.pdf"]["revisions"] == 80
    assert pinned["classic-81.pdf"]["reason"] == "revision-count"
    assert pinned["pages-3000.pdf"]["over"] is False
    assert pinned["pages-3000.pdf"]["pages"] == 3000
    assert pinned["pages-3001.pdf"]["reason"] == "page-count"
    assert pinned["objstm-3999.pdf"]["over"] is False
    assert pinned["objstm-3999.pdf"]["members"] == 3999
    assert pinned["objstm-4000.pdf"]["reason"] == "objstm"
    assert pinned["xref-80.pdf"]["over"] is False
    assert pinned["xref-80.pdf"]["revisions"] == 80
    assert pinned["xref-81.pdf"]["reason"] == "revision-count"
    assert pinned["xref-81.pdf"]["revisions"] == 81

    peaks = {}
    for name, blob in cases.items():
        path = tmp_path / f"{name}.pdf"
        path.write_bytes(blob)
        modes = ["/v1/unredact"]
        if name == "objstm-stream":
            modes = ["/v1/unredact", "/v1/lift", "/v1/redact-locate", "/v1/recover"]
        if name in {"fanout", "fanout-wide", "deep"}:
            modes = ["/v1/unredact", "direct"]
        for mode in modes:
            got = run(path, mode)
            peaks[f"{name} {mode}"] = got["hwm"]
            if name in reasons and mode != "direct":
                assert got["budget"]["reason"] == reasons[name], name
            if mode == "direct":
                assert got["refuse"] == "SL-UNREDACT-LIMIT", got
                assert got["status"] != "RangeError"
            else:
                assert got["status"] == 413, (name, mode, got)
                assert got["refuse"] in {"SL-UNREDACT-LIMIT", "SL-RECOVER-LIMIT"}
            assert got["hwm"] < 128 * 1024, (name, mode, got["hwm"])
    peak_path = Path("/tmp/pdfmem/audit-peaks.json")
    peak_path.parent.mkdir(parents=True, exist_ok=True)
    peak_path.write_text(json.dumps(peaks, indent=2))
    (tmp_path / "peaks.json").write_text(json.dumps(peaks, indent=2))


def test_isolate_gaps_refuse_before_the_peak(tmp_path: Path) -> None:
    """Shapes that passed the earlier caps and still crossed 128 MB.

    Page/stream sums account for payload size. Newline, tab, and zero-padded
    xref headers count before the parse. /XRefX and /ObjStmX use the parser's
    token rules. One revision cannot repeat an object id without bound.
    A shared font or contents chain is not walked once per page past the cap.
    A two-page file that shares one font still reports that font on both pages.
    """
    def pages(count: int, pad: str = "", extra: str = "") -> bytes:
        body = (
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 1 0 R "
            + pad
            + extra
            + ">>"
        )
        parts = [b"%PDF-1.4\n"]
        for i in range(1, count + 1):
            parts.append(f"{i} 0 obj\n{body}\nendobj\n".encode())
        parts.append(b"trailer\n<<>>\nstartxref\n0\n%%EOF\n")
        return b"".join(parts)

    def streams(pages_n: int, streams_n: int, payload: int) -> bytes:
        parts = [b"%PDF-1.4\n"]
        body = "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 1 0 R >>"
        for i in range(1, pages_n + 1):
            parts.append(f"{i} 0 obj\n{body}\nendobj\n".encode())
        raw = b"A" * payload
        for i in range(pages_n + 1, pages_n + streams_n + 1):
            parts.append(
                f"{i} 0 obj\n<< /Length {payload} >>\nstream\n".encode()
                + raw
                + b"\nendstream\nendobj\n"
            )
        parts.append(b"trailer\n<<>>\nstartxref\n0\n%%EOF\n")
        return b"".join(parts)

    def xref_headers(header: bytes, times: int = 1) -> bytes:
        parts = [b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\nxref\n"]
        row = b"0000000000 65535 f \n"
        for i in range(times):
            parts.append(header.replace(b"{i}", str(i).encode()))
            parts.append(row)
            parts.append(row)
        parts.append(b"trailer\n<<>>\nstartxref\n0\n%%EOF\n")
        return b"".join(parts)

    cases = {
        "pad30": pages(3000, pad="x" * 30),
        "ps1000": streams(1000, 1000, 1),
        "pc400": streams(1749, 1750, 400),
        "nl": xref_headers(b"0\n70000\n"),
        "tab": xref_headers(b"0\t70000\n"),
        "tabend": xref_headers(b"0 70000\t"),
        "zero": xref_headers(b"0 000000000070000\n"),
        "nl17": b"".join(
            [b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\nxref\n"]
            + [f"{i * 4000}\n4000\n".encode() for i in range(17)]
            + [b"trailer\n<<>>\nstartxref\n0\n%%EOF\n"]
        ),
        "free-nl": b"".join(
            [b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\nxref\n"]
            + [b"0\n4096\n0000000000 65535 f \n" for _ in range(18)]
            + [b"trailer\n<<>>\nstartxref\n0\n%%EOF\n"]
        ),
        "dups": b"%PDF-1.4\n" + b"1 0 obj\n<<>>\nendobj\n" * 30 + b"trailer\n<<>>\nstartxref\n0\n%%EOF\n",
        "xrefx": b"%PDF-1.4\n"
        + b"".join(
            f"{i} 0 obj\n<< /Type /XRefX /Size 1 /Pad ({'x' * 600}) >>\nendobj\n".encode()
            for i in range(1, 81)
        )
        + b"trailer\n<<>>\nstartxref\n0\n%%EOF\n",
        "objstmx": b"%PDF-1.4\n1 0 obj\n<< /Type /ObjStmX /N 60000 /First 0 /Length 1 >>\nstream\n.\nendstream\nendobj\ntrailer\n<<>>\nstartxref\n0\n%%EOF\n",
        "nzeros": b"%PDF-1.4\n1 0 obj\n<< /Type /ObjStm /N 00000000060000 /First 0 /Length 1 >>\nstream\n.\nendstream\nendobj\ntrailer\n<<>>\nstartxref\n0\n%%EOF\n",
        "refs5": pages(2000, extra="/A 1 0 R /B 1 0 R /C 1 0 R "),
    }
    # Shared resources: 3,000 pages, one font dict, 120 fonts.
    font_refs = " ".join(f"/F{i} {i + 3} 0 R" for i in range(120))
    fani = [b"%PDF-1.4\n", f"2 0 obj\n<< /Font << {font_refs} >> >>\nendobj\n".encode()]
    fani.extend(f"{i} 0 obj\n<< /Type /Font >>\nendobj\n".encode() for i in range(3, 123))
    fani.extend(
        f"{200 + i} 0 obj\n<< /Type /Page /Resources 2 0 R >>\nendobj\n".encode() for i in range(3000)
    )
    fani.append(b"trailer\n<<>>\nstartxref\n0\n%%EOF\n")
    cases["fani"] = b"".join(fani)
    chain = [b"%PDF-1.4\n"]
    for depth in range(31):
        nxt = 3500 + depth + 1
        chain.append(f"{3500 + depth} 0 obj\n<< /Contents {nxt} 0 R >>\nendobj\n".encode())
    chain.extend(
        f"{i} 0 obj\n<< /Type /Page /Contents 3500 0 R >>\nendobj\n".encode() for i in range(1, 801)
    )
    chain.append(b"trailer\n<<>>\nstartxref\n0\n%%EOF\n")
    cases["chain"] = b"".join(chain)
    shared = (
        b"%PDF-1.4\n"
        b"3 0 obj\n<< /Type /Page /Resources 5 0 R /Contents 6 0 R >>\nendobj\n"
        b"4 0 obj\n<< /Type /Page /Resources 5 0 R /Contents 6 0 R >>\nendobj\n"
        b"5 0 obj\n<< /Font << /F1 7 0 R >> >>\nendobj\n"
        b"6 0 obj\n<< /Length 8 >>\nstream\nBT (Hi) Tj ET\nendstream\nendobj\n"
        b"7 0 obj\n<< /Type /Font /BaseFont /Helv >>\nendobj\n"
        b"trailer\n<<>>\nstartxref\n0\n%%EOF\n"
    )
    reasons = {
        "pad30": "page-bytes",
        "ps1000": "page-streams",
        "pc400": "page-streams",
        "nl": "xref-rows",
        "tab": "xref-rows",
        "tabend": "xref-rows",
        "zero": "xref-rows",
        "nl17": "xref-rows",
        "free-nl": "xref-rows",
        "dups": "repeated-id",
        "xrefx": "revision-bytes",
        "objstmx": "objstm",
        "nzeros": "objstm",
        "refs5": "follow-refs",
        "fani": "shared-walk",
        "chain": "shared-walk",
    }
    folder = tmp_path / "gaps"
    folder.mkdir()
    for name, blob in cases.items():
        (folder / f"{name}.pdf").write_bytes(blob)
    (folder / "shared.pdf").write_bytes(shared)
    node = shutil.which("node")
    assert node
    budget_script = f"""
import {{ readFileSync, readdirSync }} from "node:fs";
import {{ pdfHistoryOverBudget, locatePdfHistory }} from {json.dumps(str(OVERLAY))};
const out = {{}};
for (const name of readdirSync(process.argv[1])) {{
  if (!name.endsWith(".pdf")) continue;
  const bytes = new Uint8Array(readFileSync(process.argv[1] + "/" + name));
  out[name] = pdfHistoryOverBudget(bytes);
}}
const shared = new Uint8Array(readFileSync(process.argv[1] + "/shared.pdf"));
const hist = await locatePdfHistory(shared);
out.sharedFonts = (hist.page_revisions || []).map((p) => (p.graph && p.graph.Font) || []);
out.sharedRefuse = hist.refuse_code || "";
process.stdout.write(JSON.stringify(out));
"""
    proc = subprocess.run(
        [node, "--no-warnings", "--input-type=module", "-e", budget_script, str(folder)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr[-500:]
    got = json.loads(proc.stdout)
    for name, reason in reasons.items():
        assert got[f"{name}.pdf"]["reason"] == reason, (name, got[f"{name}.pdf"])
        assert got[f"{name}.pdf"]["over"] is True
    assert got["nzeros.pdf"]["members"] == 60000
    assert got["objstmx.pdf"]["members"] == 60000
    assert got["sharedRefuse"] == ""
    assert got["sharedFonts"] == [["7 0"], ["7 0"]]
    index = ROOT / "workers" / "download-tracker" / "src" / "index.js"
    route_script = f"""
import {{ readFileSync }} from "node:fs";
import worker from {json.dumps(str(index))};
function hwm() {{
  return Number(readFileSync("/proc/self/status", "utf8").split("VmHWM:")[1].split("\\n")[0].trim().split(/\\s+/)[0]);
}}
const bytes = readFileSync(process.argv[1]);
const mode = process.argv[2];
const b64 = Buffer.from(bytes).toString("base64");
const res = await worker.fetch(new Request("https://spectrallock.test" + mode, {{
  method: "POST",
  headers: {{ "Content-Type": "application/json", "User-Agent": "Mozilla/5.0" }},
  body: JSON.stringify({{ b64, op: "locate" }}),
}}), {{}});
const data = JSON.parse(await res.text());
process.stdout.write(JSON.stringify({{ status: res.status, refuse: data.refuse_code || "", hwm: hwm() }}));
"""
    routes = {
        "pad30": ["/v1/unredact"],
        "ps1000": ["/v1/unredact", "/v1/lift", "/v1/redact-locate"],
        "pc400": ["/v1/unredact"],
        "nl17": ["/v1/unredact"],
        "dups": ["/v1/unredact", "/v1/lift", "/v1/redact-locate"],
        "fani": ["/v1/unredact", "/v1/lift"],
        "chain": ["/v1/redact-locate"],
        "xrefx": ["/v1/unredact"],
        "nzeros": ["/v1/unredact"],
    }
    for name, modes in routes.items():
        for mode in modes:
            proc = subprocess.run(
                [node, "--no-warnings", "--input-type=module", "-e", route_script, str(folder / f"{name}.pdf"), mode],
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
            assert proc.returncode == 0, (name, mode, proc.stderr[-400:])
            row = json.loads(proc.stdout)
            assert row["status"] == 413, (name, mode, row)
            assert row["refuse"] == "SL-UNREDACT-LIMIT"
            assert row["hwm"] < 128 * 1024, (name, mode, row["hwm"])


def _leading_zero_copies(copies: int, width: int, size: int, eofs: int) -> bytes:
    """`copies` of numeric id 1, each spelled with a different run of leading zeros."""
    body = b"<<" + (b"A" * size) + b">>"
    parts = [b"%PDF-1.4\n"]
    for i in range(copies):
        ident = ("0" * (i % max(width, 1))) + "1"
        parts.append(f"{ident} 0 obj\n".encode() + body + b"\nendobj\n")
    parts.append(b"trailer\n<<>>\nstartxref\n0\n")
    parts.extend([b"%%EOF\n"] * eofs)
    return b"".join(parts)


def test_page_pad_revision_words_and_leading_zero_ids(tmp_path: Path) -> None:
    """The caps that still let a file through just under the line.

    A 30-byte /Pad on 3,000 pages with no MediaBox is 261,000 body bytes.
    70 revisions whose file product is 2,961,700 sit under 3,000,000.
    Leading zeros and a second %%EOF do not reset the copy count.
    """
    pad = b"x" * 30
    page = b"<< /Type /Page /Parent 2 0 R /Contents 1 0 R /Pad (" + pad + b") >>"
    parts = [b"%PDF-1.4\n"]
    for i in range(1, 3001):
        parts.append(f"{i} 0 obj\n".encode() + page + b"\nendobj\n")
    parts.append(b"trailer\n<<>>\nstartxref\n0\n%%EOF\n")
    pages_pad = b"".join(parts)
    assert len(pages_pad) == 310_933

    bare = [b"%PDF-1.4\n", b"1 0 obj\n<< /Type /Page >>\nendobj\n"]
    for _ in range(70):
        bare.append(b"trailer\n<<>>\nstartxref\n0\n%%EOF\n")
    grid = b"".join(bare)
    gap = 42_310 - len(grid) - len(b" /W ()")
    assert gap > 0
    grid = grid.replace(b"<< /Type /Page >>", b"<< /Type /Page /W (" + (b"w" * gap) + b") >>", 1)
    assert len(grid) == 42_310
    assert 70 * len(grid) == 2_961_700

    shapes = {
        "pagespad3000x30": pages_pad,
        "gridbig70x150": grid,
    }
    for copies, width, size in ((20, 20, 100), (40, 40, 100), (60, 60, 300), (80, 80, 300)):
        shapes[f"dupLZ{copies}x{width}x{size}"] = _leading_zero_copies(copies, width, size, 1)
        shapes[f"dup2r{copies}x{width}x{size}"] = _leading_zero_copies(copies, width, size, 2)

    folder = tmp_path / "tight"
    folder.mkdir()
    for name, blob in shapes.items():
        (folder / f"{name}.pdf").write_bytes(blob)
    node = shutil.which("node")
    assert node
    budget_script = f"""
import {{ readFileSync, readdirSync }} from "node:fs";
import {{ pdfHistoryOverBudget }} from {json.dumps(str(OVERLAY))};
const out = {{}};
for (const name of readdirSync(process.argv[1])) {{
  const bytes = new Uint8Array(readFileSync(process.argv[1] + "/" + name));
  out[name] = pdfHistoryOverBudget(bytes);
}}
process.stdout.write(JSON.stringify(out));
"""
    proc = subprocess.run(
        [node, "--no-warnings", "--input-type=module", "-e", budget_script, str(folder)],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr[-400:]
    budgets = json.loads(proc.stdout)
    assert budgets["pagespad3000x30.pdf"]["reason"] == "page-bytes"
    assert budgets["gridbig70x150.pdf"]["reason"] == "revision-bytes"
    for name in shapes:
        if name.startswith("dup"):
            assert budgets[f"{name}.pdf"]["reason"] == "repeated-id", (name, budgets[f"{name}.pdf"])

    index = ROOT / "workers" / "download-tracker" / "src" / "index.js"
    route_script = f"""
import {{ readFileSync }} from "node:fs";
import worker from {json.dumps(str(index))};
function hwm() {{
  return Number(readFileSync("/proc/self/status", "utf8").split("VmHWM:")[1].split("\\n")[0].trim().split(/\\s+/)[0]);
}}
const bytes = readFileSync(process.argv[1]);
const mode = process.argv[2];
const b64 = Buffer.from(bytes).toString("base64");
const res = await worker.fetch(new Request("https://spectrallock.test" + mode, {{
  method: "POST",
  headers: {{ "Content-Type": "application/json", "User-Agent": "Mozilla/5.0" }},
  body: JSON.stringify({{ b64, op: "locate", filename: "shape.pdf" }}),
}}), {{}});
const data = JSON.parse(await res.text());
if (data && data.stack && String(data.stack).includes("Invalid string length")) {{
  throw new Error("RangeError");
}}
process.stdout.write(JSON.stringify({{
  status: res.status, refuse: data.refuse_code || "", hwm: hwm(),
}}));
"""
    modes = ["/v1/unredact", "/v1/lift", "/v1/redact-locate", "/v1/recover"]
    for name in shapes:
        for mode in modes:
            proc = subprocess.run(
                [node, "--no-warnings", "--input-type=module", "-e", route_script, str(folder / f"{name}.pdf"), mode],
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
            assert proc.returncode == 0, (name, mode, proc.stderr[-400:])
            row = json.loads(proc.stdout)
            assert row["status"] == 413, (name, mode, row)
            assert row["refuse"] in {"SL-UNREDACT-LIMIT", "SL-RECOVER-LIMIT"}
            assert row["hwm"] < 128 * 1024, (name, mode, row["hwm"])


def _pad_pages(count: int, pad: int) -> bytes:
    body = (
        b"<< /Type /Page /Parent 2 0 R /Contents 1 0 R /Pad ("
        + (b"x" * pad)
        + b") >>"
    )
    parts = [b"%PDF-1.4\n"]
    for i in range(1, count + 1):
        parts.append(f"{i} 0 obj\n".encode() + body + b"\nendobj\n")
    parts.append(b"trailer\n<<>>\nstartxref\n0\n%%EOF\n")
    return b"".join(parts)


def _dummy_eof_copies(copies: int, size: int = 0) -> bytes:
    """Same numeric id, `copies` times, plus that many bare %%EOF markers and no xref."""
    body = b"<<>>" if size <= 0 else b"<<" + (b"A" * size) + b">>"
    parts = [b"%PDF-1.4\n"]
    for _ in range(copies):
        parts.append(b"1 0 obj\n" + body + b"\nendobj\n")
    parts.append(b"trailer\n<<>>\nstartxref\n0\n")
    parts.extend([b"%%EOF\n"] * copies)
    return b"".join(parts)


def test_short_pad_and_dummy_eof_copies(tmp_path: Path) -> None:
    """Pads under 256,000 body bytes, and %%EOF markers that are not xref revisions.

    3,000 MediaBox pages stay inside the page-body cap. A 10-byte /Pad on that
    many pages does not. Bare %%EOF markers do not raise the copy cap.
    """
    shapes = {
        "pagespad3000x10": _pad_pages(3000, 10),
        "pagespad3000x20": _pad_pages(3000, 20),
        "pagespad3000x28": _pad_pages(3000, 28),
        "dup-eof-20": _dummy_eof_copies(20),
        "dup-eof-50": _dummy_eof_copies(50, 300),
        "dup-eof-80": _dummy_eof_copies(80, 300),
    }
    assert len(shapes["pagespad3000x20"]) > 0
    folder = tmp_path / "near"
    folder.mkdir()
    for name, blob in shapes.items():
        (folder / f"{name}.pdf").write_bytes(blob)
    node = shutil.which("node")
    assert node
    budget_script = f"""
import {{ readFileSync, readdirSync }} from "node:fs";
import {{ pdfHistoryOverBudget }} from {json.dumps(str(OVERLAY))};
const out = {{}};
for (const name of readdirSync(process.argv[1])) {{
  const bytes = new Uint8Array(readFileSync(process.argv[1] + "/" + name));
  out[name] = pdfHistoryOverBudget(bytes);
}}
process.stdout.write(JSON.stringify(out));
"""
    proc = subprocess.run(
        [node, "--no-warnings", "--input-type=module", "-e", budget_script, str(folder)],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr[-400:]
    budgets = json.loads(proc.stdout)
    for name in ("pagespad3000x10", "pagespad3000x20", "pagespad3000x28"):
        assert budgets[f"{name}.pdf"]["reason"] == "page-bytes", (name, budgets[f"{name}.pdf"])
    for name in ("dup-eof-20", "dup-eof-50", "dup-eof-80"):
        assert budgets[f"{name}.pdf"]["reason"] == "repeated-id", (name, budgets[f"{name}.pdf"])
    index = ROOT / "workers" / "download-tracker" / "src" / "index.js"
    route_script = f"""
import {{ readFileSync }} from "node:fs";
import worker from {json.dumps(str(index))};
function hwm() {{
  return Number(readFileSync("/proc/self/status", "utf8").split("VmHWM:")[1].split("\\n")[0].trim().split(/\\s+/)[0]);
}}
const bytes = readFileSync(process.argv[1]);
const mode = process.argv[2];
const b64 = Buffer.from(bytes).toString("base64");
const res = await worker.fetch(new Request("https://spectrallock.test" + mode, {{
  method: "POST",
  headers: {{ "Content-Type": "application/json", "User-Agent": "Mozilla/5.0" }},
  body: JSON.stringify({{ b64, op: "locate", filename: "shape.pdf" }}),
}}), {{}});
const data = JSON.parse(await res.text());
process.stdout.write(JSON.stringify({{ status: res.status, refuse: data.refuse_code || "", hwm: hwm() }}));
"""
    pad_modes = ["/v1/unredact", "/v1/lift", "/v1/redact-locate"]
    dup_modes = ["/v1/unredact", "/v1/lift", "/v1/redact-locate", "/v1/recover"]
    plan = [(name, pad_modes) for name in ("pagespad3000x10", "pagespad3000x20", "pagespad3000x28")]
    plan += [(name, dup_modes) for name in ("dup-eof-20", "dup-eof-50", "dup-eof-80")]
    for name, modes in plan:
        for mode in modes:
            proc = subprocess.run(
                [node, "--no-warnings", "--input-type=module", "-e", route_script, str(folder / f"{name}.pdf"), mode],
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
            assert proc.returncode == 0, (name, mode, proc.stderr[-400:])
            row = json.loads(proc.stdout)
            assert row["status"] == 413, (name, mode, row)
            assert row["refuse"] in {"SL-UNREDACT-LIMIT", "SL-RECOVER-LIMIT"}
            assert row["hwm"] < 128 * 1024, (name, mode, row["hwm"])


def _hex_pages(count: int, nbytes: int) -> bytes:
    hexed = b"AB" * nbytes
    body = b"<< /Type /Page /Parent 2 0 R /Contents 1 0 R /Pad <" + hexed + b"> >>"
    parts = [b"%PDF-1.4\n"]
    for i in range(1, count + 1):
        parts.append(f"{i} 0 obj\n".encode() + body + b"\nendobj\n")
    parts.append(b"trailer\n<<>>\nstartxref\n0\n%%EOF\n")
    return b"".join(parts)


def _dup_with_xref_spice(copies: int, size: int, spice: bytes) -> bytes:
    body = b"<<" + (b"A" * size) + b">>"
    parts = [b"%PDF-1.4\n"]
    for _ in range(copies):
        parts.append(b"1 0 obj\n" + body + b"\nendobj\n")
        parts.append(spice)
        if not spice.endswith(b"\n"):
            parts.append(b"\n")
    parts.append(b"trailer\n<<>>\nstartxref\n0\n%%EOF\n")
    return b"".join(parts)


def test_hex_pads_and_spoofed_xref_copies(tmp_path: Path) -> None:
    """Hex pads and dummy xref tokens must not raise the memory caps.

    pages3000 has no page strings. rev80's repeated bodies stay within the
    short-copy limit and are indexed by real xref n-rows.
    """
    spices = {
        "comment": b"% xref\n",
        "minimal": b"xref\n0 1\n0000000000 65535 f \ntrailer\n<<>>\nstartxref\n0\n",
        "fake-xref": b"9 0 obj\n<< /Type /XRef >>\nendobj\n",
    }
    shapes = {
        "hex3000x2": _hex_pages(3000, 2),
        "hex3000x5": _hex_pages(3000, 5),
        "pages3000": _page_objects(3000),
        "rev80": _incremental(80),
    }
    for spice, blob in spices.items():
        for copies, size in ((20, 100), (50, 100), (50, 300), (80, 100)):
            shapes[f"{spice}-{copies}x{size}"] = _dup_with_xref_spice(copies, size, blob)
    folder = tmp_path / "spoof"
    folder.mkdir()
    for name, blob in shapes.items():
        (folder / f"{name}.pdf").write_bytes(blob)
    node = shutil.which("node")
    assert node
    budget_script = f"""
import {{ readFileSync, readdirSync }} from "node:fs";
import {{ pdfHistoryOverBudget }} from {json.dumps(str(OVERLAY))};
const out = {{}};
for (const name of readdirSync(process.argv[1])) {{
  const bytes = new Uint8Array(readFileSync(process.argv[1] + "/" + name));
  out[name] = pdfHistoryOverBudget(bytes);
}}
process.stdout.write(JSON.stringify(out));
"""
    proc = subprocess.run(
        [node, "--no-warnings", "--input-type=module", "-e", budget_script, str(folder)],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr[-400:]
    budgets = json.loads(proc.stdout)
    assert budgets["pages3000.pdf"]["over"] is False
    assert budgets["rev80.pdf"]["over"] is False
    assert budgets["hex3000x2.pdf"]["reason"] == "page-bytes"
    assert budgets["hex3000x5.pdf"]["reason"] == "page-bytes"
    for name in shapes:
        if name in {"pages3000", "rev80", "hex3000x2", "hex3000x5"}:
            continue
        assert budgets[f"{name}.pdf"]["reason"] == "repeated-id", (name, budgets[f"{name}.pdf"])
    index = ROOT / "workers" / "download-tracker" / "src" / "index.js"
    route_script = f"""
import {{ readFileSync }} from "node:fs";
import worker from {json.dumps(str(index))};
function hwm() {{
  return Number(readFileSync("/proc/self/status", "utf8").split("VmHWM:")[1].split("\\n")[0].trim().split(/\\s+/)[0]);
}}
const bytes = readFileSync(process.argv[1]);
const mode = process.argv[2];
const b64 = Buffer.from(bytes).toString("base64");
const res = await worker.fetch(new Request("https://spectrallock.test" + mode, {{
  method: "POST",
  headers: {{ "Content-Type": "application/json", "User-Agent": "Mozilla/5.0" }},
  body: JSON.stringify({{ b64, op: "locate", filename: "shape.pdf" }}),
}}), {{}});
const data = JSON.parse(await res.text());
process.stdout.write(JSON.stringify({{ status: res.status, refuse: data.refuse_code || "", hwm: hwm() }}));
"""
    routes = {
        "hex3000x2": ["/v1/unredact", "/v1/lift", "/v1/redact-locate"],
        "hex3000x5": ["/v1/unredact", "/v1/lift", "/v1/redact-locate"],
        "comment-20x100": ["/v1/unredact"],
        "minimal-50x300": ["/v1/unredact"],
        "fake-xref-80x100": ["/v1/unredact", "/v1/lift"],
        "pages3000": ["/v1/unredact"],
        "rev80": ["/v1/unredact", "/v1/lift"],
    }
    for name, modes in routes.items():
        for mode in modes:
            proc = subprocess.run(
                [node, "--no-warnings", "--input-type=module", "-e", route_script, str(folder / f"{name}.pdf"), mode],
                capture_output=True,
                text=True,
                timeout=90,
                check=False,
            )
            assert proc.returncode == 0, (name, mode, proc.stderr[-400:])
            row = json.loads(proc.stdout)
            if name in {"pages3000", "rev80"}:
                assert row["status"] == 200, (name, mode, row)
            else:
                assert row["status"] == 413, (name, mode, row)
                assert row["refuse"] == "SL-UNREDACT-LIMIT"
            assert row["hwm"] < 128 * 1024, (name, mode, row["hwm"])


def _escaped_pad_pages(count: int, pad: bytes) -> bytes:
    body = b"<< /Type /Page /Parent 2 0 R /Contents 1 0 R /Pad (" + pad + b") >>"
    parts = [b"%PDF-1.4\n"]
    for i in range(1, count + 1):
        parts.append(f"{i} 0 obj\n".encode() + body + b"\nendobj\n")
    parts.append(b"trailer\n<<>>\nstartxref\n0\n%%EOF\n")
    return b"".join(parts)


def test_escaped_page_string_pads(tmp_path: Path) -> None:
    """Backslash escapes inside a page string count toward the string cap.

    pages3000 has no page strings. rev80's page objects have none either.
    """
    shapes = {
        "esc-open": _escaped_pad_pages(3000, b"\\(\\(\\("),
        "esc-close": _escaped_pad_pages(3000, b"\\)\\)\\)"),
        "esc-slash": _escaped_pad_pages(3000, b"\\\\\\\\"),
        "pages3000": _page_objects(3000),
        "rev80": _incremental(80),
    }
    folder = tmp_path / "escapes"
    folder.mkdir()
    for name, blob in shapes.items():
        (folder / f"{name}.pdf").write_bytes(blob)
    node = shutil.which("node")
    assert node
    budget_script = f"""
import {{ readFileSync, readdirSync }} from "node:fs";
import {{ pdfHistoryOverBudget }} from {json.dumps(str(OVERLAY))};
const out = {{}};
for (const name of readdirSync(process.argv[1])) {{
  const bytes = new Uint8Array(readFileSync(process.argv[1] + "/" + name));
  out[name] = pdfHistoryOverBudget(bytes);
}}
process.stdout.write(JSON.stringify(out));
"""
    proc = subprocess.run(
        [node, "--no-warnings", "--input-type=module", "-e", budget_script, str(folder)],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr[-400:]
    budgets = json.loads(proc.stdout)
    assert budgets["pages3000.pdf"]["over"] is False
    assert budgets["rev80.pdf"]["over"] is False
    for name in ("esc-open", "esc-close", "esc-slash"):
        assert budgets[f"{name}.pdf"]["reason"] == "page-bytes", (name, budgets[f"{name}.pdf"])
    index = ROOT / "workers" / "download-tracker" / "src" / "index.js"
    route_script = f"""
import {{ readFileSync }} from "node:fs";
import worker from {json.dumps(str(index))};
function hwm() {{
  return Number(readFileSync("/proc/self/status", "utf8").split("VmHWM:")[1].split("\\n")[0].trim().split(/\\s+/)[0]);
}}
const bytes = readFileSync(process.argv[1]);
const mode = process.argv[2];
const b64 = Buffer.from(bytes).toString("base64");
const res = await worker.fetch(new Request("https://spectrallock.test" + mode, {{
  method: "POST",
  headers: {{ "Content-Type": "application/json", "User-Agent": "Mozilla/5.0" }},
  body: JSON.stringify({{ b64, op: "locate", filename: "shape.pdf" }}),
}}), {{}});
const data = JSON.parse(await res.text());
process.stdout.write(JSON.stringify({{ status: res.status, refuse: data.refuse_code || "", hwm: hwm() }}));
"""
    modes = ["/v1/unredact", "/v1/lift", "/v1/redact-locate", "/v1/recover"]
    for name in shapes:
        for mode in modes:
            proc = subprocess.run(
                [node, "--no-warnings", "--input-type=module", "-e", route_script, str(folder / f"{name}.pdf"), mode],
                capture_output=True,
                text=True,
                timeout=90,
                check=False,
            )
            assert proc.returncode == 0, (name, mode, proc.stderr[-400:])
            row = json.loads(proc.stdout)
            if name in {"pages3000", "rev80"}:
                # lift of 3,000 page dictionaries has no picture, so it stays the
                # existing opaque refusal. The other routes stay HTTP 200.
                if name == "pages3000" and mode == "/v1/lift":
                    assert row["status"] == 409, (name, mode, row)
                    assert row["refuse"] == "SL-UNREDACT-OPAQUE"
                else:
                    assert row["status"] == 200, (name, mode, row)
                assert row["refuse"] not in {"SL-UNREDACT-LIMIT", "SL-RECOVER-LIMIT"}
            else:
                assert row["status"] == 413, (name, mode, row)
                assert row["refuse"] in {"SL-UNREDACT-LIMIT", "SL-RECOVER-LIMIT"}
            assert row["hwm"] < 128 * 1024, (name, mode, row["hwm"])


def _page_with_fragment(count: int, fragment: bytes) -> bytes:
    body = b"<< /Type /Page /Parent 2 0 R /Contents 1 0 R " + fragment + b" >>"
    parts = [b"%PDF-1.4\n"]
    for i in range(1, count + 1):
        parts.append(f"{i} 0 obj\n".encode() + body + b"\nendobj\n")
    parts.append(b"trailer\n<<>>\nstartxref\n0\n%%EOF\n")
    return b"".join(parts)


def test_backslash_before_page_string(tmp_path: Path) -> None:
    """A '(' after a backslash outside a string is still a literal.

    pages3000 has no page strings. rev80's page objects have none either.
    """
    shapes = {
        "pad-slash": _page_with_fragment(3000, b"/Pad\\(abcdef)"),
        "pad-two": _page_with_fragment(3000, b"/Pad \\\\(abcdef)"),
        "pad-space": _page_with_fragment(3000, b"/Pad \\(abcdef)"),
        "pad-array": _page_with_fragment(3000, b"/Pad [\\(abcdef)]"),
        "pages3000": _page_objects(3000),
        "rev80": _incremental(80),
    }
    folder = tmp_path / "slashopen"
    folder.mkdir()
    for name, blob in shapes.items():
        (folder / f"{name}.pdf").write_bytes(blob)
    node = shutil.which("node")
    assert node
    budget_script = f"""
import {{ readFileSync, readdirSync }} from "node:fs";
import {{ pdfHistoryOverBudget }} from {json.dumps(str(OVERLAY))};
const out = {{}};
for (const name of readdirSync(process.argv[1])) {{
  const bytes = new Uint8Array(readFileSync(process.argv[1] + "/" + name));
  out[name] = pdfHistoryOverBudget(bytes);
}}
process.stdout.write(JSON.stringify(out));
"""
    proc = subprocess.run(
        [node, "--no-warnings", "--input-type=module", "-e", budget_script, str(folder)],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr[-400:]
    budgets = json.loads(proc.stdout)
    assert budgets["pages3000.pdf"]["over"] is False
    assert budgets["rev80.pdf"]["over"] is False
    for name in ("pad-slash", "pad-two", "pad-space", "pad-array"):
        assert budgets[f"{name}.pdf"]["reason"] == "page-bytes", (name, budgets[f"{name}.pdf"])
    index = ROOT / "workers" / "download-tracker" / "src" / "index.js"
    route_script = f"""
import {{ readFileSync }} from "node:fs";
import worker from {json.dumps(str(index))};
function hwm() {{
  return Number(readFileSync("/proc/self/status", "utf8").split("VmHWM:")[1].split("\\n")[0].trim().split(/\\s+/)[0]);
}}
const bytes = readFileSync(process.argv[1]);
const mode = process.argv[2];
const b64 = Buffer.from(bytes).toString("base64");
const res = await worker.fetch(new Request("https://spectrallock.test" + mode, {{
  method: "POST",
  headers: {{ "Content-Type": "application/json", "User-Agent": "Mozilla/5.0" }},
  body: JSON.stringify({{ b64, op: "locate", filename: "shape.pdf" }}),
}}), {{}});
const data = JSON.parse(await res.text());
process.stdout.write(JSON.stringify({{ status: res.status, refuse: data.refuse_code || "", hwm: hwm() }}));
"""
    modes = ["/v1/unredact", "/v1/lift", "/v1/redact-locate", "/v1/recover"]
    for name in shapes:
        for mode in modes:
            proc = subprocess.run(
                [node, "--no-warnings", "--input-type=module", "-e", route_script, str(folder / f"{name}.pdf"), mode],
                capture_output=True,
                text=True,
                timeout=90,
                check=False,
            )
            assert proc.returncode == 0, (name, mode, proc.stderr[-400:])
            row = json.loads(proc.stdout)
            if name in {"pages3000", "rev80"}:
                if name == "pages3000" and mode == "/v1/lift":
                    assert row["status"] == 409, (name, mode, row)
                    assert row["refuse"] == "SL-UNREDACT-OPAQUE"
                else:
                    assert row["status"] == 200, (name, mode, row)
                assert row["refuse"] not in {"SL-UNREDACT-LIMIT", "SL-RECOVER-LIMIT"}
            else:
                assert row["status"] == 413, (name, mode, row)
                assert row["refuse"] in {"SL-UNREDACT-LIMIT", "SL-RECOVER-LIMIT"}
            assert row["hwm"] < 128 * 1024, (name, mode, row["hwm"])
