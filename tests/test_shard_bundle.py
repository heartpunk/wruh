import hashlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from ayxg.codec import loads
from ayxg.expr import TypedExpr

from extractor.car import BLOCK_SIZE, read_part, write_archive
from extractor.shard_bundle import describe_range, merge_catalog, write_catalog, write_shard


def occurrence(address):
    return {"static_occurrence_id": address, "origin": {"object_offset": address}}


def extraction(address, expressions, *, gaps=()):
    return {
        "schema": "wruh-fresh-instructions-v1",
        "declarations": [],
        "architecture": {},
        "occurrences": [occurrence(address)],
        "local_edges": [{
            "edge_id": {"static_occurrence_id": address, "outcome_id": ordinal},
            "summary": {"mirrored_pc": expression},
        } for ordinal, expression in enumerate(expressions)],
        "unmodeled": list(gaps),
    }


def _read_varint(stream):
    value = 0
    shift = 0
    while byte := stream.read(1):
        value |= (byte[0] & 127) << shift
        if not byte[0] & 128:
            return value
        shift += 7
    raise ValueError("missing varint")


def _frames(data):
    """Read CAR fixture blocks independently of the production writer."""
    stream = io.BytesIO(data)
    header = stream.read(_read_varint(stream))
    # Canonical CBOR: map {roots: [CID tag + binary identity prefix], version: 1}.
    assert header.startswith(bytes.fromhex("a265726f6f747381d82a58250001711220"))
    assert header.endswith(b"\x67version\x01")
    result = []
    while stream.tell() < len(data):
        section = stream.read(_read_varint(stream))
        cid, payload = section[:36], section[36:]
        assert cid[:1] == b"\x01" and cid[2:4] == b"\x12\x20"
        assert hashlib.sha256(payload).digest() == cid[4:]
        result.append((cid, payload))
    assert result[0][0] == header[13:49]
    return result


class ShardBundleTest(unittest.TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.output = self.directory / "out.car"
        self.metadata = {
            "image_sha256": "image",
            "inventory": {"decoded": 4, "unresolved": [{"start": 1, "end": 2}], "unexamined": []},
            "loaded_image": {"objects": [{"sha256": "image"}]},
        }

    def set_catalog(self, *addresses):
        write_catalog(self.directory, self.metadata, [
            describe_range(a - 1, a + 1, [occurrence(a)]) for a in addresses
        ])

    def write_shard(self, address, expressions, *, gaps=(), filename=None):
        stem = filename or str(address)
        path = self.directory / (stem + ".car")
        manifest = self.directory / (stem + ".part.json")
        expected = describe_range(address - 1, address + 1, [occurrence(address)])
        write_shard(path, manifest, "image", address - 1, address + 1,
                    extraction(address, expressions, gaps=gaps), expected)
        return path, manifest

    def merge(self, *parts):
        return merge_catalog(self.directory / "metadata.json", self.directory / "metadata.car",
                             self.directory / "metadata.part.json", parts, self.output)

    def test_car_roundtrip_and_original_sections(self):
        self.set_catalog(10, 20)
        first = TypedExpr.bv_lit(64, 11)
        second = TypedExpr.bv_lit(64, 23)
        a = self.write_shard(10, [first, first])
        b = self.write_shard(20, [second])
        counts = self.merge(b, a)[:3]
        self.assertEqual(counts, (2, 3, 0))
        bundle = _frames(self.output.read_bytes())
        meta = _frames((self.directory / "metadata.car").read_bytes())
        left = _frames(a[0].read_bytes())
        right = _frames(b[0].read_bytes())
        self.assertEqual(bundle[1:], meta + left + right)
        self.assertEqual(json.loads(meta[-1][1]), self.metadata)
        for blocks, expected in ((left, [first, first]), (right, [second])):
            decoded = loads(blocks[-1][1].decode())["extraction"]["local_edges"]
            self.assertEqual([edge["summary"]["mirrored_pc"] for edge in decoded], expected)
        prior = self.output.read_bytes()
        self.merge(a, b)
        self.assertEqual(self.output.read_bytes(), prior)

    def test_multiblock_unixfs(self):
        output = self.directory / "big.car"
        manifest = self.directory / "big.json"
        payload = (b"01234567" * (BLOCK_SIZE // 8)) + b"tail"
        write_archive(payload, {"schema": "fixture"}, output, manifest)
        frames = _frames(output.read_bytes())
        self.assertEqual([key[1] for key, _ in frames], [0x71, 0x70, 0x55, 0x55])
        self.assertEqual(b"".join(data for _, data in frames[2:]), payload)
        for cid, _ in frames[2:]:
            self.assertIn(cid, frames[1][1])
        self.assertEqual(read_part(output, manifest).size, output.stat().st_size)

    def test_missing_duplicate_unexpected_and_tampering_are_rejected(self):
        self.set_catalog(10, 20)
        expr = TypedExpr.bv_lit(64, 11)
        a = self.write_shard(10, [expr])
        b = self.write_shard(20, [expr])
        c = self.write_shard(30, [expr])
        self.output.write_bytes(b"prior")
        for parts, error in (([a], "count differs"), ([a, a], "duplicate shard"),
                             ([a, c], "missing shard"), ([a, b, c], "count differs")):
            with self.subTest(parts=parts):
                with self.assertRaisesRegex(ValueError, error):
                    self.merge(*parts)
                self.assertEqual(self.output.read_bytes(), b"prior")
        manifest = json.loads(b[1].read_bytes())
        b[1].write_text(json.dumps({**manifest, "edges": 30}))
        with self.assertRaisesRegex(ValueError, "does not match its manifest"):
            self.merge(a, b)
        b[1].write_text(json.dumps(manifest))
        b[0].write_bytes(b[0].read_bytes()[:-1])
        with self.assertRaisesRegex(ValueError, "does not match its manifest"):
            self.merge(a, b)
        self.assertEqual(self.output.read_bytes(), b"prior")

    def test_matching_catalog_with_overlapping_ranges_is_rejected(self):
        self.set_catalog(10, 11)
        expr = TypedExpr.bv_lit(64, 11)
        a = self.write_shard(10, [expr])
        b = self.write_shard(11, [expr])
        with self.assertRaisesRegex(ValueError, "range or coverage differs"):
            self.merge(a, b)

    def test_site_digest_and_metadata_root_must_match_catalog(self):
        self.set_catalog(10)
        gap = {"static_occurrence_id": 10, "reason": "unavailable"}
        shard = self.write_shard(10, [], gaps=[gap])
        catalog = self.directory / "metadata.json"
        saved = json.loads(catalog.read_bytes())
        for key, value, message in (("metadata_root", "wrong", "metadata differs"),
                                    ("ranges", [{**saved["ranges"][0], "sites_sha256": "wrong"}],
                                     "coverage differs")):
            with self.subTest(key=key):
                catalog.write_text(json.dumps({**saved, key: value}))
                with self.assertRaisesRegex(ValueError, message):
                    self.merge(shard)
        catalog.write_text(json.dumps(saved))
        self.assertEqual(self.merge(shard)[:3], (1, 0, 1))

    def test_empty_range_missing_edge_and_duplicate_category_are_rejected(self):
        self.set_catalog(10)
        with self.assertRaisesRegex(ValueError, "empty extraction range"):
            describe_range(9, 11, [])
        with self.assertRaisesRegex(ValueError, "modeled by an edge"):
            self.write_shard(10, [])
        with self.assertRaisesRegex(ValueError, "explicitly unmodeled"):
            self.write_shard(10, [TypedExpr.bv_lit(64, 11)],
                             gaps=[{"static_occurrence_id": 10}])
