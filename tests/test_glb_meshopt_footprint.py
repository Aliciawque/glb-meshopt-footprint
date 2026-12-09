import json
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from glb_meshopt_footprint import NAMES, audit

ROOT = Path(__file__).resolve().parents[1]
EXT = "EXT_meshopt_compression"


def document(bin_size=51):
    return {"asset": {"version": "2.0"}, "buffers": [{"byteLength": bin_size}],
            "extensionsUsed": [EXT], "bufferViews": []}


def view(fb=0, start=16, compressed_at=4, name=EXT):
    return {"buffer": fb, "byteOffset": start, "byteLength": 8,
            "extensions": {name: {"buffer": 0, "byteOffset": compressed_at, "byteLength": 4,
                                   "byteStride": 4, "count": 2, "mode": "ATTRIBUTES"}}}


def glb(doc, n=52):
    body = json.dumps(doc, separators=(",", ":")).encode()
    body += b" " * (-len(body) % 4)
    return (struct.pack("<4sIII4s", b"glTF", 2, 28 + len(body) + n, len(body), b"JSON")
            + body + struct.pack("<I4s", n, b"BIN\x00") + bytes(n))


class CLITests(unittest.TestCase):
    def cmd(self, raw, *args):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "test.glb"
            path.write_bytes(raw)
            return subprocess.run([sys.executable, "-B", str(ROOT / "glb_meshopt_footprint.py"),
                                   str(path), *args], capture_output=True, text=True, timeout=10)

    def test_embedded_budget_and_distinct_union(self):
        doc = document()
        doc["bufferViews"] = [view(), view(compressed_at=6), view(start=20),
                              {"buffer": 0, "byteOffset": 32, "byteLength": 5}]
        r = self.cmd(glb(doc), "--max-embedded-fallback", "11")
        self.assertEqual(r.returncode, 1, r.stderr)
        result = json.loads(r.stdout)
        self.assertEqual((result["compressed_embedded_bytes"], result["fallback_embedded_bytes"]),
                         (6, 12))
        self.assertEqual(result["stored_view_union_bytes"], 23)
        self.assertEqual(result["unattributed_bin_bytes_excluding_padding"], 28)
        self.assertEqual(result["bin_padding_bytes"], 1)
        self.assertEqual(self.cmd(glb(doc), "--max-embedded-fallback", "12").returncode, 0)

    def test_marker_optional_for_both_extensions(self):
        for name in NAMES:
            for marker in (False, True):
                with self.subTest(name=name, marker=marker):
                    doc = document()
                    doc["extensionsUsed"] = doc["extensionsRequired"] = [name]
                    extra = {"byteLength": 20}
                    if marker:
                        extra["extensions"] = {name: {"fallback": True}}
                    doc["buffers"].append(extra)
                    doc["bufferViews"] = [view(1, 0, 4, name), view(1, 4, 8, name)]
                    r = self.cmd(glb(doc), "--max-embedded-fallback", "0")
                    self.assertEqual(r.returncode, 0, r.stderr)
                    out = json.loads(r.stdout)
                    self.assertEqual(out["compressed_embedded_bytes"], 8)
                    self.assertEqual(out["fallback_embedded_bytes"], 0)
                    self.assertEqual(out["fallback_logical_view_bytes"], 12)
                    self.assertEqual(out["fallback_logical_declared_buffer_bytes"], 20)

    def test_placeholders_are_namespaced_by_buffer_index(self):
        doc = document()
        doc["extensionsRequired"] = [EXT]
        doc["buffers"] += [{"byteLength": 8}, {"byteLength": 8}]
        doc["bufferViews"] = [view(1, 0), view(2, 0)]
        r = self.cmd(glb(doc))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout)["fallback_logical_view_bytes"], 16)

    def test_cross_category_overlap_never_double_counts_total(self):
        doc = document()
        doc["bufferViews"] = [view(start=6)]
        r = self.cmd(glb(doc))
        self.assertEqual(r.returncode, 0, r.stderr)
        out = json.loads(r.stdout)
        self.assertEqual(out["compressed_fallback_overlap_bytes"], 2)
        self.assertEqual(out["stored_view_union_bytes"], 10)

    def test_plain_glb_returns_zero_meshopt_bytes(self):
        doc = document()
        del doc["extensionsUsed"]
        doc["bufferViews"] = [{"buffer": 0, "byteLength": 20}]
        r = self.cmd(glb(doc))
        self.assertEqual(r.returncode, 0, r.stderr)
        out = json.loads(r.stdout)
        self.assertIsNone(out["meshopt_extension"])
        self.assertEqual(out["compressed_embedded_bytes"], 0)
        self.assertEqual(out["ordinary_buffer_view_bytes"], 20)

    def test_fails_closed_on_out_of_scope_and_out_of_bounds(self):
        variants = [
            (lambda d: d["buffers"][0].update(uri="other.bin"), "buffer URI"),
            (lambda d: d.update(images=[{"uri": "x.png"}]), "image URI"),
            (lambda d: d["bufferViews"].append(view(start=48)), "range outside"),
            (lambda d: d["bufferViews"].append(view(compressed_at=49)), "range outside"),
            (lambda d: d["bufferViews"].append(view(start=True)), "must be an integer"),
            (lambda d: d.update(extensionsUsed=["KHR_meshopt_compression", EXT]), "mixed"),
            (lambda d: d["buffers"][0].update(extensions={EXT: {"fallback": True}}), "marked fallback"),
        ]
        for mutate, reason in variants:
            with self.subTest(reason=reason):
                doc = document()
                doc["bufferViews"] = [view()]
                mutate(doc)
                r = self.cmd(glb(doc))
                self.assertEqual((r.returncode, r.stdout), (2, ""))
                self.assertIn(reason, r.stderr)

    def test_placeholder_required_and_not_an_ordinary_source(self):
        doc = document()
        doc["buffers"].append({"byteLength": 12})
        doc["bufferViews"] = [view(1, 0)]
        r = self.cmd(glb(doc))
        self.assertIn("placeholder requires", r.stderr)
        doc["extensionsRequired"] = [EXT]
        doc["bufferViews"].append({"buffer": 1, "byteLength": 1})
        r = self.cmd(glb(doc))
        self.assertEqual(r.returncode, 2)
        self.assertIn("ordinary view", r.stderr)

    def test_truncation_and_bin_padding(self):
        raw = glb(document())
        self.assertEqual(self.cmd(raw[:-1]).returncode, 2)
        self.assertIn("beyond padding", self.cmd(glb(document(bin_size=48))).stderr)

    def test_real_meshoptimizer_encoded_pair(self):
        for label, expected in (("embedded", 36), ("placeholder", 0)):
            with self.subTest(label=label):
                out = audit(ROOT / "examples" / f"{label}.glb")
                self.assertGreater(out["compressed_embedded_bytes"], 0)
                self.assertEqual(out["fallback_embedded_bytes"], expected)
                self.assertEqual(out["fallback_logical_view_bytes"], 36 - expected)
