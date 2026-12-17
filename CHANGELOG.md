# Changelog

## 2026-12-17

The hosted pixel budget is 2,000,000 pixels. Each side is at most 16,384. It had been 40,000,000. A photograph of about 12 megapixels is refused before decode. The hosted PNG decoder for a full-budget 2000 by 1000 picture stays under the 128 MB Workers isolate. Local Python peaks are samples of one machine and move with pixel content. See `IMAGE_MEMORY_NOTE`.

Hosted PDF history refuses `SL-UNREDACT-LIMIT` ("That PDF history is too big to open safely.") when the PDF is longer than 2 MiB plus 64 KiB of wrapper, or when its stream payloads sum to more than 2 MiB. The refusal happens before those bytes are copied. The 16 MiB inflate cap is unchanged. A hit on that per-stream cap still says "That picture is too big to open safely."

2026-12-17 samples, after that bound, through `unredactFromB64`: 60 Flate streams (base64 length 1,310,984) peaked at 81,844–81,904 KB. 90 Flate streams (base64 length 1,966,424) peaked at 90,704–91,432 KB. A stream sum of exactly 2 MiB peaked at 93,540 KB in one sample. These are local samples. All of them are under the 128 MB isolate.

2026-12-17 correction: `IMAGE_MEMORY_NOTE` keeps the earlier flat-sample figures (145,116 KB, 145,120 KB, 105,732 KB) and appends a later local sample. Peak RSS depends on pixel content and on the machine. The 128 MB claim is the hosted decoder.

2026-12-17 correction: a hosted POST is limited to 2,000,000 base64 characters, which decodes to at most 1,500,000 bytes. That is the cap a main upload hits. The 2 MiB stream-sum figure is the parser ceiling for a buffer passed in directly; the route does not hand a main upload of that size to the parser. `twin_b64` uses the same 2,000,000-character cap and is refused before decode. PDF history also refuses when the object count is over 6,000, before the per-object lists are built. `/v1/recover` answers `SL-RECOVER-LIMIT` with HTTP 413.

2026-12-17 samples after the object cap, for a 1,500,000-byte PDF of 26,053 small objects (base64 length 2,000,000): direct `unredactFromB64` 63,240 KB, `POST /v1/unredact` 80,844 KB, `POST /v1/recover` 80,884 KB. Each is a refusal. An 8 MiB `twin_b64` was refused at 123,664 KB before decode. A 40 MiB twin was refused at 330,180 KB and a 100 MiB twin at 740,288 KB. Those two larger peaks are the request body already in the process; the twin is not base64-decoded.

2026-12-17 correction: 6,000 small objects on the unredact routes peaked about 154–158 MB, so that count is no longer an accepted boundary. Accepted hosted history is at most 4,000 objects, 4,000 streams, 3,000 `/Type /Page` objects, and 80 incremental revisions (`%%EOF` or classic xref). Uncompressed ObjStm `/N` members count toward the object budget. 200 revisions are refused before the revision graph is built, which bounds that response. Local samples at the accepted boundaries: 4,000 empty objects peaked at 81,852 KB on `POST /v1/unredact`, 81,748 KB on `POST /v1/lift`, and 80,904 KB on `POST /v1/redact-locate`. 3,000 page objects with `/Contents` peaked at 112,796 KB on `/v1/unredact` and 90,020 KB on `/v1/recover`. 80 revisions peaked at 107,872 KB on `/v1/unredact`. A 200-revision PDF was refused at 70,904 KB. 5,248 one-byte streams were refused at 69,100 KB.

2026-12-17 correction: the 40 MiB and 100 MiB twin peaks above are for a body that already carried Content-Length. A chunked upload has no Content-Length. The reader now counts bytes and stops once the body passes 4,008,192 bytes, before the rest is buffered and before base64 decode. A chunked 40 MiB main `b64` was refused at 59,576 KB. A chunked 40 MiB `twin_b64` was refused at 61,728 KB. A chunked 100 MiB twin on `/v1/recover` was refused at 63,148 KB.
