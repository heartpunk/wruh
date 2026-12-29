import hashlib
import io
import json
import tempfile
import unittest
from pathlib import Path

import dag_cbor

from ayxg.cbor_codec import decode_document, loads
from ayxg.expr import Declaration, TermSort, TypedExpr

from extractor.linear.architecture import ArchitectureLayout
from extractor.linear.artifact import (
    Assignment, DecodedInstructionEvidence, EdgeId, LocalEdge, Occurrence,
    OutcomeId, StaticOccurrenceId, StepSummary, Target,
)
from extractor.linear.fresh import FreshInstructions

from extractor.linear.car import BLOCK_SIZE, read_part, write_native_archive
from extractor.linear.shard_bundle import describe_range, merge_catalog, write_catalog, write_shard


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
            "loaded_image": {"objects": [{"sha256": "image"}], "dependencies": [], "load_sha256": "a" * 64},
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
                    extraction(address, expressions, gaps=gaps), expected, load_sha256="a" * 64)
        return path, manifest

    def merge(self, *parts):
        return merge_catalog(self.directory / "metadata.json", self.directory / "metadata.car",
                             self.directory / "metadata.part.json", parts, self.output)

    def test_load_identity_and_closure_are_mandatory(self):
        self.set_catalog(10)
        shard = self.write_shard(10, [TypedExpr.bv_lit(64, 11)])
        catalog = self.directory / "metadata.json"
        catalog.write_text(json.dumps({**json.loads(catalog.read_text()),
                                       "schema": "wruh-fresh-catalog-dag-cbor-v1"}))
        with self.assertRaisesRegex(ValueError, "invalid or empty"):
            self.merge(shard)
        self.metadata["loaded_image"]["load_sha256"] = "b" * 64
        self.set_catalog(10)
        with self.assertRaisesRegex(ValueError, "shard load identity"):
            self.merge(shard)
        self.metadata["loaded_image"]["load_sha256"] = "a" * 64
        self.metadata["loaded_image"]["dependencies"] = [{"provider": None}]
        self.set_catalog(10)
        with self.assertRaisesRegex(ValueError, "unresolved runtime"):
            self.merge(shard)
        self.assertFalse(self.output.exists())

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
        self.assertTrue(all(cid[1] == 0x71 for cid, _ in bundle))
        self.assertEqual(dag_cbor.decode(meta[-1][1]), self.metadata)
        for blocks, expected in ((left, [first, first]), (right, [second])):
            decoded = loads(blocks[-1][1])["extraction"]["local_edges"]
            self.assertEqual([edge["summary"]["mirrored_pc"] for edge in decoded], expected)
        prior = self.output.read_bytes()
        self.merge(a, b)
        self.assertEqual(self.output.read_bytes(), prior)

    def test_fresh_shard_interns_terms_across_edge_fields(self):
        site = StaticOccurrenceId(10)
        image = "0" * 64
        declaration = Declaration("r", TermSort.bv(64))
        term = TypedExpr.var("r", declaration.sort)
        for _ in range(18):
            term = TypedExpr.binary("bv_add", term, term)
        arch = ArchitectureLayout("AMD64", (), (), "rip", "rsp", 64, "Iend_LE", "Iend_LE")
        fresh = FreshInstructions(
            (declaration,),
            (Occurrence(site, DecodedInstructionEvidence(image, 10, "90", "AMD64", "long64", "nop", 10, 0)),),
            (LocalEdge(EdgeId(site, OutcomeId(0)), 10, StepSummary(
                TypedExpr.bool_lit(True), (Assignment("r", term),), Target("symbolic", term), term,
            )),),
            arch,
        )
        raw = fresh.to_data(sparse=True)
        self.assertIsInstance(raw["local_edges"][0]["summary"]["mirrored_pc"], dict)
        typed = fresh.to_data(sparse=True, keep_exprs=True)
        self.assertIs(typed["local_edges"][0]["summary"]["mirrored_pc"], term)
        manifest = self.output.with_suffix(".part.json")
        expected = describe_range(9, 11, typed["occurrences"])
        write_shard(self.output, manifest, image, 9, 11, typed, expected, load_sha256="a" * 64)
        encoded = _frames(self.output.read_bytes())[-1][1]
        document = decode_document(encoded)
        dag = document["expression_dag"]
        self.assertEqual(len(dag["nodes"]), 20)
        summary = document["payload"]["extraction"]["local_edges"][0]["summary"]
        selected = (summary["guard"], summary["mirrored_pc"], summary["target"]["value"],
                    summary["simultaneous_update"][0]["value"])
        self.assertTrue(all(set(ref) == {"$expr"} for ref in selected))
        self.assertEqual(len({dag["roots"][ref["$expr"]] for ref in selected[1:]}), 1)
        self.assertLess(len(encoded), 4096)
        hydrated = loads(encoded)["extraction"]["local_edges"][0]["summary"]
        self.assertIs(hydrated["mirrored_pc"], hydrated["target"]["value"])
        self.assertIs(hydrated["mirrored_pc"], hydrated["simultaneous_update"][0]["value"])

    def test_large_payload_stays_one_native_dag_cbor_block(self):
        output = self.directory / "big.car"
        manifest = self.directory / "big.json"
        payload = (b"01234567" * (BLOCK_SIZE // 8)) + b"tail"
        encoded = dag_cbor.encode({"payload": payload})
        write_native_archive(encoded, {"schema": "fixture", "payload_codec": "dag-cbor"},
                             output, manifest)
        frames = _frames(output.read_bytes())
        self.assertEqual([key[1] for key, _ in frames], [0x71, 0x71])
        self.assertEqual(dag_cbor.decode(frames[1][1]), {"payload": payload})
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


if __name__ == "__main__":
    unittest.main()
