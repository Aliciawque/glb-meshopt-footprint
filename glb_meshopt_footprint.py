#!/usr/bin/env python3
"""Account for stored and logical meshopt ranges in a single embedded GLB."""

import argparse
import json
import struct
import sys
from collections import defaultdict
from pathlib import Path

NAMES = {"EXT_meshopt_compression", "KHR_meshopt_compression"}
MAX_JSON = 16 * 1024 * 1024


class Invalid(ValueError):
    pass


def need(ok, message):
    if not ok:
        raise Invalid(message)


def obj(value, name):
    need(type(value) is dict, f"{name} must be an object")
    return value


def arr(value, name):
    need(type(value) is list, f"{name} must be an array")
    return value


def integer(value, name, low=0):
    need(type(value) is int and value >= low, f"{name} must be an integer >= {low}")
    return value


def strict_pairs(pairs):
    result = {}
    for key, value in pairs:
        need(key not in result, f"duplicate JSON key: {key!r}")
        result[key] = value
    return result


def bad_constant(value):
    raise Invalid(f"invalid JSON constant {value}")


def parse_glb(path):
    with path.open("rb") as stream:
        size = stream.seek(0, 2)
        stream.seek(0)
        header = stream.read(20)
        need(len(header) == 20, "truncated GLB header")
        magic, version, declared, json_len, kind = struct.unpack("<4sIII4s", header)
        need(magic == b"glTF" and version == 2, "expected GLB version 2")
        need(declared == size, "GLB header length does not match file")
        need(kind == b"JSON" and 0 < json_len <= MAX_JSON and json_len % 4 == 0
             and 20 + json_len + 8 <= size, "expected bounded aligned JSON then BIN")
        doc = json.loads(stream.read(json_len).decode("utf-8"), object_pairs_hook=strict_pairs,
                         parse_constant=bad_constant)
        bin_len, kind = struct.unpack("<I4s", stream.read(8))
        need(kind == b"BIN\x00" and bin_len % 4 == 0 and 28 + json_len + bin_len == size,
             "expected exactly one aligned BIN chunk and no extra chunks")
        return obj(doc, "JSON root"), size, json_len, bin_len


def extensions(item, context):
    return obj(item.get("extensions", {}), context + ".extensions")


def string_set(doc, key):
    values = arr(doc.get(key, []), key)
    need(all(type(v) is str for v in values), f"{key} must contain strings")
    need(len(set(values)) == len(values), f"{key} must not repeat names")
    return set(values)


def span(item, lengths, context):
    b = integer(item.get("buffer"), context + ".buffer")
    start = integer(item.get("byteOffset", 0), context + ".byteOffset")
    size = integer(item.get("byteLength"), context + ".byteLength", 1)
    need(b < len(lengths) and start + size <= lengths[b], f"{context} range outside its buffer")
    return b, start, start + size


def total(ranges):
    end = length = 0
    for a, b in sorted(ranges):
        if b > end:
            length += b - max(a, end)
            end = b
    return length


def audit(path):
    doc, size, json_len, bin_len = parse_glb(path)
    meta = obj(doc.get("asset"), "asset")
    need(meta.get("version") == "2.0", "expected glTF asset.version 2.0")
    need(meta.get("minVersion", "2.0") == "2.0", "unsupported asset.minVersion")
    used = string_set(doc, "extensionsUsed")
    required = string_set(doc, "extensionsRequired")
    need(required <= used, "extensionsRequired must be listed in extensionsUsed")
    need(len(used & NAMES) <= 1, "mixed EXT/KHR meshopt files are outside this profile")
    active = next(iter(used & NAMES), None)
    for image in arr(doc.get("images", []), "images"):
        need("uri" not in obj(image, "image"), "image URI outside single-BIN profile")

    buffers = arr(doc.get("buffers"), "buffers")
    need(bool(buffers), "no embedded buffer 0")
    lengths = []
    marked = set()
    for i, item in enumerate(buffers):
        label = f"buffers[{i}]"
        item = obj(item, label)
        need("uri" not in item, f"{label}: buffer URI outside single-BIN profile")
        lengths.append(integer(item.get("byteLength"), label + ".byteLength", 1))
        for name in extensions(item, label).keys() & NAMES:
            need(name == active, f"{label}: undeclared meshopt extension")
            data = obj(item["extensions"][name], label + ".meshopt")
            fallback = data.get("fallback", False)
            need(type(fallback) is bool, f"{label}: fallback must be boolean")
            if fallback:
                marked.add(i)
    need(0 <= bin_len - lengths[0] <= 3, "BIN length differs from buffer 0 beyond padding")

    compressed, fallback, ordinary, rows = [], [], [], []
    logical = defaultdict(list)
    for i, item in enumerate(arr(doc.get("bufferViews", []), "bufferViews")):
        label = f"bufferViews[{i}]"
        item = obj(item, label)
        b, a, z = span(item, lengths, label)
        ext = extensions(item, label)
        names = ext.keys() & NAMES
        need(not names or names == {active}, f"{label}: undeclared or mixed meshopt extension")
        if not names:
            need(b == 0 and b not in marked, f"{label}: ordinary view references fallback/unsupported buffer")
            ordinary.append((a, z))
            continue
        data = obj(ext[active], label + ".meshopt")
        cb, ca, cz = span(data, lengths, label + ".meshopt")
        need(cb == 0 and cb not in marked, f"{label}: compressed source not embedded or marked fallback")
        stride = integer(data.get("byteStride"), label + ".meshopt.byteStride", 1)
        count = integer(data.get("count"), label + ".meshopt.count", 1)
        need(stride * count == z - a, f"{label}: parent length differs from count * byteStride")
        need(data.get("mode") in ("ATTRIBUTES", "TRIANGLES", "INDICES"),
             f"{label}: unsupported meshopt mode")
        compressed.append((ca, cz))
        if b == 0:
            fallback.append((a, z))
        else:
            need(active in required, f"{label}: placeholder requires {active} in extensionsRequired")
            logical[b].append((a, z))
        rows.append({"view": i, "compressed": [ca, cz], "fallback_buffer": b,
                     "fallback_range": [a, z], "fallback_storage": "embedded" if b == 0 else "logical"})
    need(set(range(1, len(buffers))) == set(logical), "unclassified non-BIN buffer")
    c, f, o = map(total, (compressed, fallback, ordinary))
    all_ranges = total(compressed + fallback + ordinary)
    return {
        "meshopt_extension": active, "meshopt_required": active in required,
        "glb_bytes": size, "json_chunk_bytes": json_len, "bin_chunk_bytes": bin_len,
        "bin_padding_bytes": bin_len - lengths[0], "container_header_bytes": 28,
        "compressed_embedded_bytes": c, "fallback_embedded_bytes": f,
        "fallback_logical_view_bytes": sum(total(v) for v in logical.values()),
        "fallback_logical_declared_buffer_bytes": sum(lengths[i] for i in logical),
        "ordinary_buffer_view_bytes": o,
        "compressed_fallback_overlap_bytes": c + f - total(compressed + fallback),
        "stored_view_union_bytes": all_ranges,
        "unattributed_bin_bytes_excluding_padding": lengths[0] - all_ranges,
        "meshopt_views": rows,
    }


def cli(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("glb", type=Path)
    parser.add_argument("--max-embedded-fallback", type=int, metavar="BYTES")
    args = parser.parse_args(argv)
    try:
        if args.max_embedded_fallback is not None:
            integer(args.max_embedded_fallback, "fallback limit")
        result = audit(args.glb)
    except (OSError, ValueError, RecursionError, struct.error) as exc:
        print(f"Unsupported or invalid input: {exc}", file=sys.stderr)
        return 2
    result["fallback_budget_bytes"] = args.max_embedded_fallback
    passed = (args.max_embedded_fallback is None
              or result["fallback_embedded_bytes"] <= args.max_embedded_fallback)
    result["fallback_budget_pass"] = passed
    print(json.dumps(result, indent=2))
    return int(not passed)


if __name__ == "__main__":
    raise SystemExit(cli())
