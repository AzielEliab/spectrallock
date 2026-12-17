---
name: SpectralLock
description: Use when calling SpectralLock hosted /v1 or installing the local package. Dual surface: Worker /v1 + catalog MCP. This Worker /v1/mesh/* PROXY to aziel-runtime via AZIEL_RUNTIME. Suite mesh default OFF. QNM-BUILD-1.0 live|locked|isolated. QNS-CD-1.0 hub cite / Worker mesh cross-map only (photon QNS1 packet transfer). No Node Gate. No public qnsd proxy. No auto-heal. Rosetta spectral analysis — same lenses as Aziel Corpus Library OCR (overlays, ink/page). Author Aziel Eliab.
---

# SpectralLock

Rosetta spectral analysis software (RSA-2.0 family). Same SpectralLock lenses as Aziel Corpus Library OCR: overlays plus ink/page targets. LIVE modes: `zero`, `tazel`, `vyrn`, `uv` (aliases `ultraviolet`, `uv-light`, `uvsa`), `rosetta`, `zen`, `chaos`, `balance`, `candle` (aliases `candlelight`, `candle-light`), `indent` (aliases `indentation`, `suppress-ink`, `ink-suppress`, `revealer-indent`), `lemon` (aliases `lemon-ink`, `hidden-lemon`, `invisible-ink-lemon`), `pigment` (aliases `restore-pigment`, `lost-pigment`, `restore-lost-pigment`). Honest unredact family: `unredact` / `lift` / `redact-locate` with ops `locate`, `lift`, `recover`, `refuse`. Locate leftover / historical page bytes and residual only — never invent letters. Opaque rewrite with nothing left refuses `SL-UNREDACT-OPAQUE`. OCR only after structural recovery. Honest handwriting family: `handwriting` / `handwrite` / `ink-hand` / `forgery-scan` with ops `analyze`, `compare`, `side-by-side`, `graph`, `forgery-indicators`, `refuse`. Synthetic scan heuristics of ink on paper. Stub: `spectrometer`, `forensic`, `invent_mark`. Author: **Aziel Eliab**.

**THIS IS:** Rosetta spectral analysis — SpectralLock lenses, overlays, and ink/page modes, aligned with [Aziel Corpus Library OCR](https://www.azielcorpuslibrary.net/ocr).

Always send `User-Agent: Mozilla/5.0`. Cloudflare Workers may 403 an empty agent.

## Call these URLs

- Worker OpenAPI: https://spectrallock-download-tracker.vibelock.workers.dev/openapi.json
- Catalog OpenAPI: https://aziel-runtime.vibelock.workers.dev/openapi.json
- MCP: `POST https://aziel-runtime.vibelock.workers.dev/mcp`
- Live skill (this markdown): `GET https://spectrallock-download-tracker.vibelock.workers.dev/v1/skill`
- Suite mesh: `GET https://spectrallock-download-tracker.vibelock.workers.dev/v1/mesh` (PROXY; default OFF; QNS-CD-1.0 cross-map)
- Corpus OCR (reference): https://www.azielcorpuslibrary.net/ocr
- llms.txt: `GET https://spectrallock-download-tracker.vibelock.workers.dev/llms.txt`
- ai.txt: `GET https://spectrallock-download-tracker.vibelock.workers.dev/ai.txt`
- cite.json: `GET https://spectrallock-download-tracker.vibelock.workers.dev/cite.json`

Ops (do **not** increment downloads or views):

| Method | Path | What |
|--------|------|------|
| GET | `/v1/health` | Liveness. Does not increment downloads. |
| GET | `/v1/skill` | This markdown. Does not increment downloads. |
| GET | `/v1/modes` | List SpectralLock lenses (canonical ids + aliases). |
| GET | `/v1/lenses` | Alias for `/v1/modes`. |
| GET | `/v1/targets` | Ink and page targets. |
| POST | `/v1/overlay` | Rosetta spectral overlay on a posted PNG (base64). Accepts `mode`/`lens`/`lenses`, `target` (`ink`\|`page`), and `inject` (`true`\|`false`). ON is false-color membership tint (paint). OFF is gray of the same gate. Zero ignores the switch. Returns `tazel_inband_pct` and `vyrn_inband_pct` before any hit claim. 256 px preview; prefer local `spectrallock_inject.py`. |
| GET | `/v1/unredact` | Honesty banner + unredact ops (`locate`, `lift`, `recover`, `refuse`). Does not increment downloads. |
| POST | `/v1/unredact` | Locate leftover / historical page bytes. Body `{b64, op, query, twin_b64?}`. Returns `leftover_bytes`, `recovered_from`, `page_revisions`, `revision_compare`, `revision_graph` (`revisions[]` with tip-cut `copy` `{media_type, filename, b64, sha256, byte_length, source_revision}` plus surviving embeds; `edges[]` with added/replaced/deleted/freed / `page_deltas` / `redaction_ops` classified `replaced` \| `overlaid` \| `detached` \| `sanitized rewrite`; `root_startxref`, `eof_offsets`), `operator_text`, `classifications`, `recovered_characters` (page / object_id / generation / xref_revision / stream_offset / operator / font / decoded_bytes / source_revision / sha256), `ocr` (after structural only; never covered letters from context), `refuse_code` (`SL-UNREDACT-OPAQUE`). Hosted preview may cap copy size (sha256+offset cites; never invents bytes) and has no OCR engine — it does not lie about that. Aliases: `POST /v1/lift`, `POST /v1/redact-locate`. |
| GET | `/v1/recover` | Universal recover ops + LIVE vs SLOT format matrix. Does not increment downloads. Worker `/v1` present-bytes recovery. |
| POST | `/v1/recover` | Universal artifact recovery. Body `{b64, op, filename, query, twin_b64?}`. Ops: `locate` · `deep-recover` · `revision-graph` · `cross-compare` · `extract-embedded` · `scan-orphans` · `scan-metadata` · `scan-sidecars` · `scan-history` · `refuse`. Envelope: `{artifact, type, revisions, metadata, embedded, orphans, prior_content, redaction_regions, recovered, refused, provenance, no_lie}`. Present bytes only. Secrets: `secret_material_present` + path/offset; values suppressed. SLOT parsers stay SLOT; LIVE parsers stay LIVE. |
| GET | `/v1/handwriting` | Handwriting ops + LIVE vs SLOT feature matrix. Does not increment downloads. Worker `/v1` ink-on-paper scan heuristics. |
| POST | `/v1/handwriting` | Synthetic handwriting analysis of a user-supplied PNG scan/photo of paper. Body `{b64, op, filename, twin_b64?}`. Ops: `analyze` · `compare` · `side-by-side` · `graph` · `forgery-indicators` · `refuse`. Envelope: `{artifact, strokes, features, forgery_indicators, side_by_side, graph, overlays, provenance, refused, warnings, no_lie}`. Indicators / heuristics / candidates — human verification required. Confidence is pixel signal quality. Never invents marks. Heatmaps are residual overlays. Hosted 256 px PNG preview; full pipeline is the local package. |
| GET | `/v1/pigment` | Restore lost pigment ops (`restore`, `estimate`, `refuse`). Does not increment downloads. |
| POST | `/v1/pigment` | Restore lost pigment from a posted PNG. Body `{b64, op, inject?}`. Estimates faded signal where pixels still differ from the page in a supported cluster. Refuses `SL-PIGMENT-GONE` when that signal is gone and writes no new marks. `pigment_recovery` is true on this path. Hosted 256 px preview. Alias: `POST /v1/restore-pigment`. |
| GET | `/v1/mesh` | PROXY suite mesh status. Default OFF. QNM live|locked|isolated. QNS-CD-1.0 cross-map (photon QNS1). Never enables. No public qnsd proxy. |
| GET | `/v1/mesh/nodes` | PROXY Live Nodes roster (5-minute presence). Peers see the QNS-CD-1.0 cross-map. |
| POST | `/v1/mesh/{enable,disable,join,heartbeat,leave,broadcast}` | PROXY. Bearer required to enable. No auto-heal. Anon-broadcast issues a SHA-256 receipt. |

Works with ChatGPT (GPT Actions / OpenAI), Grok (xAI), Venice, Claude (Anthropic), Cursor (MCP), Glama (MCP), Perplexity, Microsoft Copilot / Bing, Google Gemini / Vertex, Mistral, Meta AI, Apple Intelligence surfaces, Amazon Q tooling, DuckAssist, You.com, Cohere, and other MCP/OpenAPI-capable assistants. Import OpenAPI as a custom tool, GPT Action, HTTP tool, or MCP connector. Catalog MCP `mesh_*` + FragGate `slug=mesh`. Suite mesh default OFF. QNM-BUILD-1.0 live|locked|isolated. QNS-CD-1.0 hub cite / Worker mesh cross-map only (photon QNS1 packet transfer; local qnsd in https://github.com/AzielEliab/qnm-node; runtime cites in https://github.com/AzielEliab/aziel-runtime). No Node Gate. No public qnsd proxy. No auto-heal.

## Example

```bash
curl -s -A 'Mozilla/5.0' https://spectrallock-download-tracker.vibelock.workers.dev/v1/health
curl -s -A 'Mozilla/5.0' https://spectrallock-download-tracker.vibelock.workers.dev/v1/skill
curl -s -A 'Mozilla/5.0' https://spectrallock-download-tracker.vibelock.workers.dev/v1/lenses
curl -s -A 'Mozilla/5.0' https://spectrallock-download-tracker.vibelock.workers.dev/v1/mesh
```

## Local (after one-click install)

```bash
curl -fsSL https://spectrallock-download-tracker.vibelock.workers.dev/install.sh | bash
spectrallock ui
spectrallock doctor
```

Then open http://127.0.0.1:8861 (loopback only).

Counted download (gzip HTTP 200, no 302): https://spectrallock-download-tracker.vibelock.workers.dev/download?asset=spectrallock-0.3.1.tar.gz
GitHub: https://github.com/AzielEliab/spectrallock

## Catalog + local UI

Author: **Aziel Eliab**. Rosetta spectral analysis. 256px hosted preview; full pipeline is the Python package. Lamb Lens: Service → Clarity → Peace. Never invent marks.

- Catalog product: https://aziel-runtime.vibelock.workers.dev/p/spectrallock/
- Catalog OpenAPI: https://aziel-runtime.vibelock.workers.dev/openapi.json
- Catalog MCP: `POST https://aziel-runtime.vibelock.workers.dev/mcp`
- This Worker skill: `GET https://spectrallock-download-tracker.vibelock.workers.dev/v1/skill`
- This Worker OpenAPI: https://spectrallock-download-tracker.vibelock.workers.dev/openapi.json
- Sample payload: `GET https://spectrallock-download-tracker.vibelock.workers.dev/v1/example`
- Suite mesh: `GET https://spectrallock-download-tracker.vibelock.workers.dev/v1/mesh` PROXY (default OFF; QNS-CD-1.0 cross-map)

Local UI: **Import JSON file** (`type=file`) and **Export JSON**. Lenses + Ink/Page + inject ON/OFF. Then `spectrallock doctor`. Worker homepage Live Nodes strip polls `GET /v1/mesh` (default OFF). QNS-CD-1.0 is a hub cite / Worker mesh cross-map only.

Color inject (operator lock 19 Sep 2026; wheel paint 2026-09-22): `--inject` / `--no-inject` on every named mode. ON paints membership from the Spectral Harmonic Wheel; OFF is luminance of the same gate; `zero` stays gray. In-band spectral math stays tazel=170° `#1EC9A5`, vyrn=350° `#C00066`, zero `#6F6485`. Wheel paint: ZERO `#325767`, CHAOS `#8D223D`, VYRN `#A22639`, UV `#9F3B2B`, TAZEL `#797A2D`, ROSETTA `#467542`, ZEN `#DFD2B5`. UV is a synthetic 365–400 nm look from an ordinary photograph. Balance never invents marks. Report `tazel_inband_pct` and `vyrn_inband_pct` before claiming a hit. An empty gate is a valid reading. Prefer `python3 spectrallock_inject.py`. Identity: Aziel Eliab. Lamb Lens: Service → Clarity → Peace. NO-LIE.

Restore lost pigment (operator lock 2026-09-22 — NO-LIE): `spectrallock pigment restore|estimate|refuse FILE` and `spectrallock restore-pigment FILE`, plus `GET|POST /v1/pigment` and `POST /v1/restore-pigment`. Estimates faded pigment where pixels still differ from the page in a supported cluster. Visible dark ink stays already-present pigment. When the faded signal is gone the op refuses `SL-PIGMENT-GONE` and writes no new marks. Receipts set `pigment_recovery` true only when this path ran. Overlay and unredact receipts keep `pigment_recovery` false. Catalog door on slug `spectrallock`: ops `pigment` and `restore-pigment` (same engine as the Worker). AMOE stays on the suite project map.

Unredact / lift-overlay (operator lock 2026-09-19 — NO-LIE): `locate` reports text still in the PDF, metadata, attachments, twin-page residual, leftover container bytes, and historical page revisions (stale `/Page` graphs, prior streams, xref/ObjStm, after-EOF, incremental `startxref`/`Prev` revision graph + per-revision tip-cut PDF/embed copies). That is reading bytes that are still present. `lift` is non-opaque residual with `--no-inject` only; heatmaps are residual overlays. Opaque sanitized rewrite with nothing left refuses `SL-UNREDACT-OPAQUE`. If leftover / historical bytes remain, `recover` surfaces them with character provenance. OCR runs only after structural recovery and never reconstructs covered letters from context. Hosted `/v1/unredact` may keep preview limits (copy-size cap cites sha256 + offsets; never invents bytes) and does not lie about capabilities. Never invent letters.

Universal recover (operator lock 2026-09-19 — NO-LIE): `spectrallock recover …` and `GET|POST /v1/recover`. Search all physically present representations (old streams, tracked changes, thumbnails, JSON/XML tombstones, metadata, attachments, siblings, SQLite freelist, Git objects when `.git` is supplied, shared strings, comments, hidden sheets, archive members) before declaring gone. Confidence is provenance quality. Audit: `docs/audit/UNIVERSAL-RECOVER-AUDIT.md`. Catalog LIVE_OPS stay honest — do not invent a FragGate `recover` door.

Handwriting / ink-hand (operator lock 2026-09-19 — NO-LIE): `spectrallock handwriting analyze|compare|graph FILE` (aliases `handwrite`, `ink-hand`, `forgery-scan`) and `GET|POST /v1/handwriting`. Synthetic image analysis of user-supplied scans/photos of physical ink on paper. Looks for stroke-weight variation, speed cues, density, bleed/feathering, baseline/slant/size shifts, erasures, tracing, and forgery indicators (tremor-copy, unnatural lifts, retouch, dual-ink, clone-stamp, compression paste-up, ductus, style-shift). Side-by-side panes + stroke/feature graph + density/bleed/erasure heatmaps. Spectral helpers (`uv`, `candle`, `indent`, `lemon`) may be cited with inject OFF. Never invents marks. An empty gate is a valid reading. Phrasing: indicator / heuristic / candidate — human verification required. Audit: `docs/audit/HANDWRITING-FORGERY-AUDIT.md`. Catalog LIVE_OPS stay honest — do not invent a FragGate `handwriting` door.

Works with ChatGPT (GPT Actions / OpenAI), Grok (xAI), Venice, Claude (Anthropic), Cursor (MCP), Glama (MCP), Perplexity, Microsoft Copilot / Bing, Google Gemini / Vertex, Mistral, Meta AI, Apple Intelligence surfaces, Amazon Q tooling, DuckAssist, You.com, Cohere, and other MCP/OpenAPI-capable assistants. Import catalog or Worker OpenAPI as a custom tool, GPT Action, HTTP tool, or MCP connector. MCP clients can use the catalog MCP endpoint. Suite mesh: `GET /v1/mesh` PROXY (default OFF). QNS-CD-1.0 cross-map (photon QNS1 packet transfer). Catalog MCP `mesh_*` + FragGate `slug=mesh`.

2026-12-17: The hosted pixel budget is 2,000,000 pixels, and each side is at most 16,384. A photograph of about 12 megapixels is refused before decode. Hosted PDF history refuses `SL-UNREDACT-LIMIT` when stream payloads sum to more than 2 MiB, before those bytes are copied. The per-stream inflate cap stays 16 MiB. Local Python memory figures are samples; peak RSS depends on pixel content and on the machine.

2026-12-17 correction: a hosted POST accepts at most 2,000,000 base64 characters (1,500,000 decoded bytes). That character cap is what a main upload hits; the 2 MiB parser ceiling applies when a larger buffer is passed in directly. `twin_b64` uses the same character cap before decode. PDF history also refuses above 6,000 objects. `/v1/recover` answers that limit with HTTP 413.

2026-12-17 correction: 6,000 small objects exceeded the isolate, so the accepted history boundary is 4,000 objects, 4,000 streams, 3,000 `/Type /Page` objects, and 80 incremental revisions. ObjStm `/N` members count toward the object budget. `extras.twin` uses the same character cap as `twin_b64`. Chunked uploads are counted while they are read and refused once the body passes 4,008,192 bytes.

2026-12-17 correction: those individual caps stay. History also refuses revisions times objects over 20,000, revisions times file length over 5,000,000, page bodies over 320 KiB, pages plus streams over 3,500, classic xref rows over 4,096, more than 128 follow references on a page, and a `/Contents` chain deeper than 32. `/Type /XRef` and lowercase `%%eof` count as revisions. ObjStm `/N` in the stream data counts. A deep contents chain answers HTTP 413. A PDF stream over the inflate cap says "That PDF stream is too big to open safely."

2026-12-17 correction: the paragraph above is not the whole bound. Page bodies refuse past 256 KiB. Pages and streams together refuse past 1,500 counts plus one unit per 4 KiB of stream payload. Revisions times file length stops at 3,000,000. One revision refuses an object id copied more than 8 times. `/XRefX` and `/ObjStmX` count, and `/N 00000000060000` is 60,000. Xref headers separated or ended by tab or newline count, including zero-padded counts and free rows, before the snapshot is copied. Shared follow steps stop at 16,384. The total follow-reference cap is 8,192, which refuses 2,000 pages with 5 references each. A classic xref over 4,096 rows is reported before the 4,000-object cap when both apply. The shapes that crossed the isolate under the previous paragraph are refused before that walk. Measured refusal peaks on this machine are under 131,072 KB: a 30-byte page pad 77,032 KB; 1,000 pages plus 1,000 streams 74,860 KB; 1,749 pages plus 1,750 streams of 400 bytes 87,656 KB; 80 revisions of a 59,355-byte file 70,412 KB; 1,297 repeated ids 70,292 KB; 1,697 repeated ids 69,748 KB; a 52,111-byte `/XRefX` file 68,284 KB; `/ObjStmX` `/N` 60,000 57,292 KB; `/N 00000000060000` 57,340 KB; 17 newline subsections of 4,000 xref rows 85,972 KB; 18 newline subsections of 4,096 free rows 87,272 KB; 3,000 pages sharing 120 fonts 75,316 KB; 3,000 pages sharing a 31-object contents chain 78,532 KB. 3,000 unpadded pages stay accepted at 118,336–120,628 KB. 80 short revisions stay accepted at 105,972–110,996 KB. 80 small `/XRefX` objects stay accepted at 74,212 KB. A two-page shared font still lists that font on both pages.

2026-12-17 correction: a 3,000-page file with no MediaBox and a 30-byte `/Pad` is 261,000 body bytes, so page bodies now refuse past 250 KiB. The MediaBox fixture stays accepted. 70 revisions whose length product is 2,961,700 were under 3,000,000, so that product now stops at 2,500,000. 80 short revisions stay accepted. Object ids are counted by numeric value. The copy cap is the greater of 8 and the revision count, so a second `%%EOF` does not allow 20 copies. Those shapes refuse under 131,072 KB: the pad 76,988–78,948 KB, the 70-revision file 69,812–69,856 KB, and leading-zero copies of 20, 40, 60, and 80, with one or two `%%EOF` markers, 64,224–65,912 KB.

2026-12-17 correction: a 10-byte `/Pad` on 3,000 pages with no MediaBox is 201,000 body bytes, under 250 KiB. Page bodies now refuse past 220 KiB. After 1,500 pages, literal bytes inside page objects refuse past 4,096. That is what refuses a 10-byte pad. The 3,000-page MediaBox fixture is 219,000 bytes, has no page literals, and stays accepted. Bare `%%EOF` markers were still counted as revisions and raised the copy cap. The copy cap now follows classic xref tables and `/Type /XRef` objects. Measured refusals before the history walk, on this machine, stayed under 131,072 KB: 10-, 20-, and 28-byte pads 74,864–77,640 KB on `/v1/unredact`, `/v1/lift`, and `/v1/redact-locate`; 20, 50, and 80 copies of one id with the same number of bare `%%EOF` markers 62,928–66,640 KB on those routes and `/v1/recover`. 3,000 MediaBox pages stay accepted at 120,472–123,392 KB. 80 short revisions stay accepted at 102,260–112,680 KB.

2026-12-17 correction: a 2-byte hex `/Pad` on 3,000 pages is 183,000 body bytes, under 220 KiB, because `<...>` was not counted. Page string bytes now include hex strings and still ignore `<<` `>>`. Bare `% xref`, a string `xref`, a one-row xref table, and `/Type /XRef` do not raise the copy cap. A repeated id may exceed 8 copies only when a real xref n-row indexes that copy and the body stays within the short rev80 copies. Measured refusals before the history walk, on this machine, stayed under 131,072 KB: 2-byte and 5-byte hex pads 73,272–74,684 KB on `/v1/unredact`, `/v1/lift`, and `/v1/redact-locate`; 20 copies of a 100-byte body with `% xref` 64,500–64,512 KB; 50 copies of a 300-byte body with a one-row xref 66,328 KB; 80 copies of a 100-byte body with `/Type /XRef` 65,484–65,532 KB. These samples are the shapes that were measured. 3,000 MediaBox pages and 80 short revisions stay accepted.

2026-12-17 correction: a backslash inside a page string was skipped, so `/Pad (\(\(\()`, `/Pad (\)\)\))`, and `/Pad (\\\\)` on 3,000 pages stayed under the 4,096 string cap and under 220 KiB. Each escape now counts its source bytes: the backslash, the escaped byte, an octal run, and a CR or LF line continuation. Measured refusals before the history walk, on this machine, stayed under 131,072 KB: those three pads 73,240–75,048 KB on `/v1/unredact`, `/v1/lift`, `/v1/redact-locate`, and `/v1/recover`. These are the shapes that were measured. 3,000 MediaBox pages and 80 short revisions stay accepted.

2026-12-17 correction: a `(` after a backslash outside a string was skipped, so `/Pad\(abcdef)`, `/Pad \\(abcdef)`, `/Pad \(abcdef)`, and `/Pad [\(abcdef)]` on 3,000 pages were not counted. Outside a string that backslash is an ordinary byte and the `(` opens the literal. `%` comments and `<...>` hex strings have no such skip. Measured refusals before the history walk, on this machine, stayed under 131,072 KB: those four pads 71,976–74,900 KB on `/v1/unredact`, `/v1/lift`, `/v1/redact-locate`, and `/v1/recover`. These are the shapes that were measured. 3,000 MediaBox pages and 80 short revisions stay accepted.
