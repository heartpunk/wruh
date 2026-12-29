"""A64 identity, selector validation and fresh extraction over actual bytes."""
from copy import deepcopy
from hashlib import sha256
import struct

import pytest
from ayxg.codec import dumps, loads

from extractor.linear.backend import Session
from extractor.linear.fresh import FreshInstructions, extract_linear, linear_site_records
from extractor.linear.instruction_inventory import Interval
from extractor.linear.shard_selector import SELECTOR_SCHEMA, validate_selector


def test_a64_bundle_roundtrip(tmp_path):
    # Header, one __TEXT segment and a single instruction-bearing section.
    path = tmp_path / "Tests"
    code = bytes.fromhex("00040091ffffffff200020d4c0035fd6010000d4")
    start = 0x200
    header = struct.pack("<8I", 0xfeedfacf, 0x100000c, 0, 8, 1, 152, 0x85, 0)
    segment = struct.pack("<II16sQQQQIIII", 25, 152, b"__TEXT", 0, 4096,
                          0, start + len(code), 5, 5, 1, 0)
    section = struct.pack("<16s16sQQIIIIIIII", b"__text", b"__TEXT", start, len(code),
                          start, 2, 0, 0, 0x80000400, 0, 0, 0)
    path.write_bytes((header + segment + section).ljust(start, b"\0") + code)
    digest = sha256(path.read_bytes()).hexdigest()
    session = Session.load(path, digest=digest, runtime_files=(), strict_deps=True)
    inventory = session.inventory([])
    assert inventory.unresolved == (Interval(start + 4, start + 8),)
    assert not inventory.unexamined
    assert [x.address - start for x in inventory.decoded] == [0, 8, 12, 16]
    assert all(i.site_key == (digest, i.address, "a64") for i in inventory.decoded)
    records = sorted(linear_site_records(inventory, chunk_size=1, seed=1))
    selector = {"schema": SELECTOR_SCHEMA, "image_sha256": digest, "start": start,
                "end": start + len(code), "occurrences": [r.to_data() for _, r in records]}
    assert list(validate_selector(selector, session.image, digest)) == records
    for name, wrong in (("architecture", "AMD64"), ("decode_mode", "long64"),
                        ("instruction_bytes", "0004")):
        bad = deepcopy(selector)
        bad["occurrences"][0]["origin"][name] = wrong
        with pytest.raises(ValueError):
            validate_selector(bad, session.image, digest)
    result = extract_linear(session, tuple(records))
    assert result.architecture.ip_view == "pc"
    assert [g.id.value for g in result.unmodeled] == [start + 16]
    add, trap, ret = result.local_edges
    assert add.summary.target.value == start + 4
    assert (trap.fault_kind, trap.summary.target.kind) == ("signal_trap", "error")
    assert ret.summary.target.kind == "symbolic"
    assert FreshInstructions.from_data(loads(dumps(result.to_data(sparse=True)))) == result
