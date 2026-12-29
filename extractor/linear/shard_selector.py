"""Prepare and validate object-relative extraction selectors for the loaded image."""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path

SELECTOR_SCHEMA = "wruh-fresh-selector-v1"


def validate_selector(selector, image, digest):
    from dataclasses import replace
    import archinfo
    from equanimity import instruction_ranges
    from extractor.linear.instruction_inventory import decode_mode
    from extractor.linear.artifact import DecodedInstructionEvidence, Occurrence, StaticOccurrenceId

    if set(selector) != {"schema", "image_sha256", "start", "end", "occurrences"}:
        raise ValueError("invalid selector fields")
    if selector["schema"] != SELECTOR_SCHEMA or selector["image_sha256"] != digest:
        raise ValueError("invalid selector schema or image digest")
    start, end = selector["start"], selector["end"]
    if type(start) is not int or type(end) is not int or not 0 <= start < end:
        raise ValueError("invalid selector window")
    if not isinstance(selector["occurrences"], list) or not selector["occurrences"]:
        raise ValueError("selector must contain occurrences")
    snapshot = image.loaded_image
    obj, = [o for o in snapshot["objects"] if o["sha256"] == digest]
    original_base = selector["occurrences"][0]["origin"]["mapped_base"]
    name = image.architecture["name"]
    mode = decode_mode(name)
    decoder = archinfo.arch_from_id(name).capstone
    ranges = tuple(instruction_ranges(obj))
    segments = [
        (segment["address"], bytes.fromhex(segment["bytes"]))
        for segment in obj["segments"] if segment["executable"]
    ]
    records = []
    previous_end = 0
    for raw in selector["occurrences"]:
        occurrence = Occurrence.from_data(raw)
        origin = occurrence.origin
        if (not isinstance(origin, DecodedInstructionEvidence)
                or origin.image_sha256 != digest
                or origin.mapped_base != original_base
                or origin.architecture != name or origin.decode_mode != mode
                or origin.object_offset is None or not start <= origin.object_offset < end
                or occurrence.id.value != origin.source or origin.source < previous_end):
            raise ValueError("invalid selector occurrence")
        code = bytes.fromhex(origin.instruction_bytes)
        # Resolve the object offset BEFORE stepping. No AYXG term or update
        # is patched. Re-disassemble at the new site for PC-relative operands.
        if original_base != obj["mapped_base"]:
            address = obj["mapped_base"] + origin.object_offset
            insn = next(decoder.disasm(code, address, count=1), None)
            if insn is None or insn.size != len(code):
                raise ValueError("invalid instruction at loaded site")
            origin = replace(origin, canonical_address=address, mapped_base=obj["mapped_base"],
                             instruction_identity=f"{insn.mnemonic} {insn.op_str}".strip())
            occurrence = Occurrence(StaticOccurrenceId(address), origin)
        if mode == "a64" and (origin.source % 4 or len(code) != 4):
            raise ValueError("invalid A64 instruction boundary")
        if not any(lo <= origin.source < origin.source + len(code) <= hi for lo, hi in ranges):
            raise ValueError("selector occurrence outside instruction ranges")
        if not 1 <= len(code) <= 15 or not any(
            address <= origin.source
            and data[origin.source - address:origin.source - address + len(code)] == code
            for address, data in segments
        ):
            raise ValueError("selector occurrence does not match executable bytes")
        records.append((origin.source, occurrence))
        previous_end = original_base + origin.object_offset + len(code)
    return tuple(records)


def prepare_catalog(args):
    from extractor.linear.linear_pipeline import prepare
    from extractor.linear.shard_bundle import describe_range, write_catalog

    settings = json.loads(args.settings.read_text())
    window = settings["window_bytes"]
    if window <= 0:
        raise ValueError("window size must be positive")
    args.scope_bytes = settings["scope_bytes"]
    # A catalog chooses instruction scope, never the scope of relocation.
    args.root_only = True
    session, records, report, digest = prepare(args)
    jobs = defaultdict(list)
    for _, occurrence in sorted(records, key=lambda record: record[0]):
        start = occurrence.origin.object_offset // window * window
        jobs[start].append(occurrence.to_data())
    if not jobs:
        raise ValueError("extraction scope contains no decoded instructions")

    directory = args.catalog
    directory.mkdir(exist_ok=True)
    if any(directory.iterdir()):
        raise ValueError("catalog destination must be empty")
    selectors = []
    ranges = []
    for start, occurrences in sorted(jobs.items()):
        filename = f"window_{start:016x}.json"
        selectors.append(filename)
        ranges.append(describe_range(start, start + window, occurrences))
        payload = {
            "schema": SELECTOR_SCHEMA, "image_sha256": digest, "start": start,
            "end": start + window, "occurrences": occurrences,
        }
        (directory / filename).write_text(json.dumps(payload, sort_keys=True) + "\n")
    (directory / "jobs.bzl").write_text("SELECTORS = " + json.dumps(selectors, indent=4) + "\n")
    write_catalog(directory, {
        "image_sha256": digest, "loaded_image": session.image.loaded_image, "inventory": report,
    }, ranges)
    filename = "image.macho" if args.catalog_name == "macho" else f"{args.catalog_name}.elf"
    (directory / filename).write_bytes(args.artifact.read_bytes())
    # A standalone Lua catalog is also a hermetic Bazel runtime provider.
    # QEMU libraries instead share the process manifest and existing ELF targets.
    if args.catalog_name == "lua":
        runtime = directory / "runtime"
        runtime.mkdir()
        libraries = []
        for obj in session.image.loaded_image["objects"]:
            path = Path(obj["path"])
            if path.resolve() == args.artifact.resolve():
                continue
            destination = runtime / obj["sha256"]
            destination.mkdir()
            (destination / path.name).write_bytes(path.read_bytes())
            libraries.append({"path": str(path), "sha256": obj["sha256"]})
        for edge in session.image.loaded_image["dependencies"]:
            if (edge["provider"] is not None and "/" in edge["name"]
                    and not any(item["path"] == edge["name"] for item in libraries)):
                libraries.append({"path": edge["name"], "sha256": edge["provider"]})
        (directory / "runtime.json").write_text(json.dumps({"libraries": libraries}))
    (directory / "BUILD.bazel").write_text(
        'filegroup(name = "runtime", srcs = glob(["runtime/*/*"], allow_empty = True), visibility = ["//visibility:public"])\n'
        f'exports_files(glob(["*.json"]) + ["{filename}", "jobs.bzl", "metadata.car"], visibility = ["//visibility:public"])\n'
    )
    (directory / "MODULE.bazel").write_text(f'module(name = "wruh_{args.catalog_name}_catalog")\n')


def main():
    from extractor.linear.extraction_args import add_arguments
    from extractor.native_runtime import preload_libstdcxx

    parser = argparse.ArgumentParser()
    add_arguments(parser)
    parser.add_argument("--settings", type=Path, required=True)
    parser.add_argument("--catalog", type=Path, required=True)
    parser.add_argument("--catalog-name", choices=("lua", "qemu", "macho"), default="lua")
    args = parser.parse_args()
    if args.scope_bytes is not None:
        parser.error("catalog uses the declared scope setting")
    preload_libstdcxx()
    prepare_catalog(args)


if __name__ == "__main__":
    main()
