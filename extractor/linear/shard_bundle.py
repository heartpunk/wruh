"""Pack checked fresh instruction ranges and assemble a standard CARv1 bundle."""
from __future__ import annotations

import argparse
import hashlib
import json
from itertools import chain
from pathlib import Path

import dag_cbor
from ayxg.cbor_codec import dumps as cbor_dumps
from ayxg.codec import dumps

from extractor.linear.car import assemble, read_part, write_native_archive

BUNDLE_SCHEMA = "wruh-fresh-bundle-v2"
SHARD_SCHEMA = "wruh-fresh-shard-v2"
CAR_BUNDLE = "wruh-fresh-bundle-dag-cbor-v2"
CAR_SHARD = "wruh-fresh-shard-dag-cbor-v2"
CAR_METADATA = "wruh-fresh-metadata-dag-cbor-v2"
CAR_CATALOG = "wruh-fresh-catalog-dag-cbor-v2"
_HEADER_FIELDS = ("schema", "declarations", "architecture")


def encode(payload, *, indent=2):
    # Root IDs are assigned in traversal order, before sorting JSON keys.
    def ordered(value):
        if isinstance(value, dict):
            if "op" in value and "sort" in value:
                return value
            return {key: ordered(value[key]) for key in sorted(value)}
        if isinstance(value, list):
            return [ordered(item) for item in value]
        return value

    return dumps(ordered(payload), indent=indent, sort_keys=True) + "\n"


def _site_ids(occurrences):
    previous = -1
    for occurrence in occurrences:
        current = occurrence["static_occurrence_id"]
        if type(current) is not int or not previous < current < 1 << 64:
            raise ValueError("unsorted, duplicate, or invalid occurrence ID")
        yield current
        previous = current


def describe_range(start, end, occurrences):
    if type(start) is not int or type(end) is not int or not 0 <= start < end < 1 << 64:
        raise ValueError("invalid occurrence range")
    digest = hashlib.sha256()
    count = 0
    for current in _site_ids(occurrences):
        obj_offset = occurrences[count]["origin"]["object_offset"]
        if type(obj_offset) is not int or not start <= obj_offset < end:
            raise ValueError("occurrence lies outside its object-relative range")
        digest.update(current.to_bytes(8, "big"))
        count += 1
    if not count:
        raise ValueError("empty extraction range")
    return {"start": start, "end": end, "sites": count, "sites_sha256": digest.hexdigest()}


def write_shard(output, manifest, digest, start, end, extraction, expected, *,
                load_sha256, source_range=None):
    occurrences = extraction["occurrences"]
    actual = describe_range(start, end, occurrences)
    if actual != expected:
        raise ValueError("shard occurrences differ from the exact selector")
    expected_ids = set(_site_ids(occurrences))
    gaps = set(_site_ids(extraction.get("unmodeled", ())))
    outcome_sites = set()
    previous = (-1, -1)
    for entry in extraction["local_edges"]:
        edge = entry["edge_id"]
        site, outcome = edge["static_occurrence_id"], edge["outcome_id"]
        if (type(site) is not int or type(outcome) is not int or outcome < 0
                or (site, outcome) <= previous):
            raise ValueError("unsorted, duplicate, or invalid local edge")
        outcome_sites.add(site)
        previous = (site, outcome)
    if gaps & outcome_sites or gaps | outcome_sites != expected_ids:
        raise ValueError("each site must be modeled by an edge or explicitly unmodeled")
    header = {key: extraction[key] for key in _HEADER_FIELDS}
    attributes = {
        "schema": CAR_SHARD, "image_sha256": digest, **actual,
        "load_sha256": load_sha256,
        "source_sites_sha256": (source_range or actual)["sites_sha256"],
        "edges": len(extraction["local_edges"]), "unmodeled": len(gaps),
        "header_sha256": hashlib.sha256(
            json.dumps(header, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest(),
    }
    payload = {"schema": SHARD_SCHEMA, "image_sha256": digest, "load_sha256": load_sha256, "extraction": extraction}
    write_native_archive(cbor_dumps(payload), {**attributes, "payload_codec": "ayxg-cbor-v1"}, output, manifest)


def write_catalog(directory, metadata, ranges, *, stem="metadata"):
    """Separate large image metadata from the small exact coverage manifest."""
    report = metadata["inventory"]
    digest = metadata["image_sha256"]
    loaded = metadata["loaded_image"]
    part_attributes = {
        "load_sha256": loaded["load_sha256"],
        "missing_dependencies": sum(d["provider"] is None for d in loaded["dependencies"]),
        "schema": CAR_METADATA, "image_sha256": digest,
        "decoded": report["decoded"], "unresolved": len(report["unresolved"]),
        "unexamined": len(report["unexamined"]),
    }
    payload = dag_cbor.encode(metadata)
    root = write_native_archive(payload, {**part_attributes, "payload_codec": "dag-cbor"}, directory / f"{stem}.car",
                         directory / f"{stem}.part.json")
    (directory / f"{stem}.json").write_text(json.dumps({
        "schema": CAR_CATALOG, "image_sha256": digest, "ranges": ranges,
        "metadata_root": root.cid.hex(), "load_sha256": loaded["load_sha256"],
    }, sort_keys=True) + "\n")


def migrate_catalog(directory):
    """Repackage a previously generated JSON-only catalog without decoding again."""
    metadata = json.loads((directory / "metadata.json").read_bytes())
    if "load_sha256" not in metadata["loaded_image"]:
        raise ValueError("unbound legacy metadata: regenerate from the ELF and its dependencies")
    expected = iter(metadata.pop("expected_occurrence_ids"))
    ranges = []
    for path in sorted(directory.glob("window_*.json")):
        selection = json.loads(path.read_bytes())
        if (selection["image_sha256"] != metadata["image_sha256"]
                or any(current != next(expected, None)
                       for current in _site_ids(selection["occurrences"]))):
            raise ValueError("previous catalog disagrees with selector")
        ranges.append(describe_range(selection["start"], selection["end"], selection["occurrences"]))
    if not ranges or next(expected, None) is not None:
        raise ValueError("previous catalog is incomplete")
    write_catalog(directory, metadata, ranges)
    build = directory / "BUILD.bazel"
    old = build.read_text()
    if '"metadata.car"' not in old:
        build.write_text(old + '\nexports_files(["metadata.car"], visibility = ["//visibility:public"])\n')


def merge_catalog(catalog, metadata, metadata_manifest, shards, output):
    catalog = json.loads(catalog.read_bytes())
    if catalog.get("schema") != CAR_CATALOG or not catalog.get("ranges"):
        raise ValueError("invalid or empty CAR catalog")
    image = catalog["image_sha256"]
    part = read_part(metadata, metadata_manifest)
    if (part.node.get("schema") != CAR_METADATA or part.node.get("payload_codec") != "dag-cbor" or part.node.get("image_sha256") != image
            or part.root.cid.hex() != catalog["metadata_root"]):
        raise ValueError("image metadata differs from the catalog")
    load = part.node.get("load_sha256")
    if (not isinstance(load, str) or len(load) != 64 or load != catalog.get("load_sha256")
            or any(c not in "0123456789abcdef" for c in load)):
        raise ValueError("invalid or mismatched catalog load identity")
    if part.node.get("missing_dependencies") != 0:
        raise ValueError("cannot merge an image with unresolved runtime dependencies")
    parts_by_start = {}
    for path, manifest in shards:
        item = read_part(path, manifest)
        start = item.node["start"]
        if start in parts_by_start:
            raise ValueError("duplicate shard range")
        parts_by_start[start] = item
    if len(parts_by_start) != len(catalog["ranges"]):
        raise ValueError("shard count differs from the catalog")
    previous, sites, edges, unmodeled = 0, 0, 0, 0
    header = None
    roots, parts = [], []
    for expected in catalog["ranges"]:
        item = parts_by_start.get(expected["start"])
        if item is None:
            raise ValueError("missing shard range")
        parts.append(item)
        node = item.node
        if node.get("load_sha256") != load:
            raise ValueError("shard load identity differs from catalog")
        actual = {key: node[key] for key in ("start", "end", "sites")}
        actual["sites_sha256"] = node["source_sites_sha256"]
        if (node.get("schema") != CAR_SHARD or node.get("payload_codec") != "ayxg-cbor-v1" or node["image_sha256"] != image
                or actual != expected or not previous <= node["start"] < node["end"]
                or node["sites"] < 1 or not 0 <= node["unmodeled"] <= node["sites"]
                or node["edges"] < node["sites"] - node["unmodeled"]):
            raise ValueError("shard range or coverage differs from the exact catalog")
        if header is not None and header != node["header_sha256"]:
            raise ValueError("shard extraction headers differ")
        header = node["header_sha256"]
        previous = node["end"]
        sites += node["sites"]
        edges += node["edges"]
        unmodeled += node["unmodeled"]
        roots.append(item.root)
    assemble({
        "schema": CAR_BUNDLE, "image_sha256": image, "metadata": part.root, "load_sha256": load,
        "shards": roots, "sites": sites, "edges": edges, "unmodeled": unmodeled,
    }, chain((part,), parts), output)
    return sites, edges, unmodeled, part.node


def main():
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    migration = commands.add_parser("migrate-catalog")
    migration.add_argument("directory", type=Path)
    merge = commands.add_parser("merge")
    for name in ("catalog", "metadata", "metadata_manifest", "output"):
        merge.add_argument(name, type=Path)
    merge.add_argument("parts", type=Path, nargs="+")
    args = parser.parse_args()
    if args.command == "migrate-catalog":
        migrate_catalog(args.directory)
        return
    arcs = {p.name.removesuffix(".car"): p for p in args.parts if p.suffix == ".car"}
    manifests = {p.name.removesuffix(".part.json"): p for p in args.parts
                 if p.name.endswith(".part.json")}
    if arcs.keys() != manifests.keys() or len(arcs) * 2 != len(args.parts):
        raise ValueError("each shard needs exactly one CAR and one manifest")
    sites, edges, unmodeled, inventory = merge_catalog(
        args.catalog, args.metadata, args.metadata_manifest,
        [(arc, manifests[name]) for name, arc in arcs.items()], args.output,
    )
    print(f"Verified all {sites} catalog occurrences ({edges} local edges, {unmodeled} unmodeled), "
          f"{inventory['decoded']} total decoded, {inventory['unresolved']} unresolved intervals, "
          f"{inventory['unexamined']} unexamined intervals.")


if __name__ == "__main__":
    main()
