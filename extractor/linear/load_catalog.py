"""Attach one process load to a pre-existing object-relative selection."""
from __future__ import annotations

import hashlib
import json

import dag_cbor

from extractor.linear.car import read_part
from extractor.linear.shard_bundle import CAR_CATALOG, CAR_METADATA, write_catalog


def bind(source, output, selected, snapshot):
    """Use archived inventory only if its executable bytes and coordinates agree.

    Archived ranges commit to original site IDs. Each shard validates these
    before forming new sites in the shared image and stepping there.
    """
    archive = json.loads(source.read_bytes())
    part = read_part(source.with_suffix(".car"), source.with_suffix(".part.json"))
    if (archive["schema"] not in (CAR_CATALOG, "wruh-fresh-catalog-dag-cbor-v1")
            or part.node["schema"] not in (CAR_METADATA, "wruh-fresh-metadata-dag-cbor-v1")
            or part.node["payload_codec"] != "dag-cbor"
            or archive["metadata_root"] != part.root.cid.hex()
            or archive["image_sha256"] != selected or part.node["image_sha256"] != selected):
        raise ValueError("invalid source catalog or selected object")
    with part.path.open("rb") as stream:
        if stream.read(len(part.prefix)) != part.prefix:
            raise ValueError("metadata CAR differs from manifest")
        stream.seek(-part.node["payload_bytes"], 2)
        data = stream.read()
    if hashlib.sha256(data).digest() != part.node["payload"].cid[4:]:
        raise ValueError("source metadata payload digest mismatch")
    metadata = dag_cbor.decode(data)
    before, = [o for o in metadata["loaded_image"]["objects"] if o["sha256"] == selected]
    after, = [o for o in snapshot["objects"] if o["sha256"] == selected]

    def executable(obj):
        return [(s["address"] - obj["mapped_base"], s["bytes"])
                for s in obj["segments"] if s["executable"]]

    if executable(before) != executable(after):
        raise ValueError("executable bytes changed under relocation; regenerate inventory")
    displacement = after["mapped_base"] - before["mapped_base"]
    inventory = metadata["inventory"]
    for field in ("unexamined", "unresolved", "data_intervals"):
        for interval in inventory[field]:
            interval["start"] += displacement
            interval["end"] += displacement
    write_catalog(output.parent, {
        "image_sha256": selected, "loaded_image": snapshot, "inventory": inventory,
    }, archive["ranges"], stem=output.stem)
