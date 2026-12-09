# GLB Meshopt Footprint

Check whether a single local GLB actually ships uncompressed meshopt fallback.
A bufferView's uncompressed byte length may refer to bytes stored in the GLB
or to a placeholder that has no payload at all. This CLI keeps them separate
and can reject an export that exceeds your stored-fallback budget.

Python 3.10+; standard library only. No decoding, rewriting, dependencies, or
network access during inspection.

```sh
python3 glb_meshopt_footprint.py examples/embedded.glb --max-embedded-fallback 0
python3 glb_meshopt_footprint.py examples/placeholder.glb --max-embedded-fallback 0
python3 -m unittest discover -s tests -v
```

The first command exits 1 (36 embedded fallback bytes); the second exits 0
(zero embedded fallback bytes; 36 logical bytes). They share identical,
real 67-byte meshoptimizer v0 position data. The optional generator
`node examples/generate.mjs /path/to/meshoptimizer` recreates these original
three-vertex fixtures with meshoptimizer 1.2.0, and checks the encoded position
stream decodes to the same bytes. Node and meshoptimizer are **not** needed
for the tool or tests.

## How to read the result

- **Compressed embedded bytes**: union of meshopt extension source ranges.
- **Fallback embedded bytes**: union of compressed views' parent ranges when the
  parent is buffer 0 and physically in the BIN chunk.
- **Fallback logical view bytes**: union of parent ranges per non-BIN placeholder,
  then summed across buffers. Declared logical buffer sizes are reported
  separately. Neither is counted as stored bytes. The optional `fallback: true`
  marker is not required for a URI-free placeholder.
- **Ordinary buffer view bytes**: union of BIN ranges of views without meshopt.
  This is not classified by texture, animation, or mesh usage.
- **Stored view union bytes** avoids counting any physical byte twice, even if
  ranges alias across categories. The compressed/fallback overlap field makes
  that particular intersection visible; do **not** add per-category totals
  to infer a physical total. Byte ranges are half-open offsets in their buffer.
- BIN padding, JSON chunk bytes (including JSON padding), container header bytes
  and other declared BIN bytes not covered by these buffer views are separate.
  Unattributed bytes are not proven waste or necessarily safe to remove.

The full GLB includes JSON: here the placeholder file is 692 bytes versus 664
for the embedded-fallback file, even though its BIN chunk is smaller (68 vs 104).
This synthetic control demonstrates the distinction, not expected real-world
compression ratios or network transfer savings.

## Scope and status codes

Only GLB 2.0 with exactly one JSON and one BIN chunk and a single embedded
physical buffer. Supports one of `EXT_meshopt_compression` or
`KHR_meshopt_compression` per file (not mixed); the latter's current registry
document is a Release Candidate. Ordinary embedded GLBs report zero meshopt
bytes. Non-BIN buffers qualify only when URI-free, referenced by meshopt parent
views, and the matching extension is required. Buffer/image URIs (including
data URIs), unknown chunks, unclassified buffers and invalid declared ranges
are rejected rather than silently omitted. JSON is bounded to 16 MiB; file
headers and JSON are read, not the BIN payload. The tool does not check the
payload, schemas, decompression, visual equivalence, external files, codec
performance, or HTTP compression.

Exit **0** means the scoped read succeeded and any budget passed; **1** means a
valid report exceeded the inclusive fallback budget; **2** means invalid or
unsupported input. Successful reads print JSON; errors print a stderr diagnostic
without a partial result.

References: [GLB 2.0](https://registry.khronos.org/glTF/specs/2.0/glTF-2.0.html#glb-file-format-specification),
[EXT meshopt fallback buffers](https://github.com/KhronosGroup/glTF/tree/main/extensions/2.0/Vendor/EXT_meshopt_compression#fallback-buffers),
[KHR meshopt fallback buffers](https://github.com/KhronosGroup/glTF/tree/main/extensions/2.0/Khronos/KHR_meshopt_compression#fallback-buffers).
MIT licensed.
