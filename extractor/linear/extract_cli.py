"""Export independent fresh instruction transitions for a loaded image."""
from __future__ import annotations

from extractor.runtime_trace import start_runtime_trace

start_runtime_trace()

import argparse
from pathlib import Path

from extractor.linear.extraction_args import add_arguments


def main() -> int:
    parser = argparse.ArgumentParser()
    # Delay importing the extraction stack so --help works without its runtime.
    add_arguments(parser)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--selector", type=Path, help="extract a validated stock ELF shard")
    parser.add_argument("--shard-manifest", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--bind-catalog", type=Path, help="bind selection metadata to this process load")
    parser.add_argument("--load-manifest", type=Path, help="require this prepared load identity")
    parser.add_argument("--select-object", type=Path, help="select a library of this process image")
    args = parser.parse_args()
    if args.bind_catalog and args.selector:
        parser.error("choose a selector or a catalog")
    if (args.select_object or args.load_manifest) and not (args.selector or args.bind_catalog):
        parser.error("--select-object and --load-manifest require --selector or --bind-catalog")
    if args.selector is not None and any(
        item is not None for item in (args.data_intervals, args.scope_bytes)
    ):
        parser.error("--selector supplies the extraction scope for a single object")
    if args.shard_manifest is not None and args.selector is None:
        parser.error("--shard-manifest requires --selector")
    from extractor.native_runtime import preload_libstdcxx
    preload_libstdcxx()

    from extractor.linear.fresh import extract_linear
    from extractor.linear.linear_pipeline import prepare
    from extractor.linear.shard_bundle import (
        BUNDLE_SCHEMA,
        SHARD_SCHEMA,
        describe_range,
        encode,
        write_shard,
    )

    if args.selector is not None or args.bind_catalog is not None:
        import hashlib
        import json

        from extractor.linear.backend import Session
        from extractor.linear.shard_selector import validate_selector

        digest = hashlib.sha256(args.artifact.read_bytes()).hexdigest()
        session = Session.from_arguments(args, digest)
        snapshot = session.image.loaded_image
        if args.select_object:
            digest = hashlib.sha256(args.select_object.read_bytes()).hexdigest()
        if args.load_manifest:
            manifest = json.loads(args.load_manifest.read_text())
            if (manifest["load_sha256"] != snapshot["load_sha256"]
                    or manifest["image_sha256"] != digest):
                raise ValueError("selection does not match the prepared load")
        if args.bind_catalog:
            from extractor.linear.load_catalog import bind
            bind(args.bind_catalog, args.output, digest, snapshot)
            return 0
        selector = json.loads(args.selector.read_text())
        records = validate_selector(selector, session.image, digest)
        # The native codec indexes TypedExpr roots before packing payload data.
        extraction = extract_linear(session, records).to_data(
            sparse=True, keep_exprs=args.shard_manifest is not None,
        )
        if args.shard_manifest is None:
            args.output.write_text(encode({
                "schema": SHARD_SCHEMA, "image_sha256": digest, "extraction": extraction,
                "load_sha256": snapshot["load_sha256"], "dependencies": snapshot["dependencies"],
            }))
        else:
            start, end = selector["start"], selector["end"]
            source = describe_range(start, end, selector["occurrences"])
            expected = describe_range(start, end, [site.to_data() for _, site in records])
            write_shard(args.output, args.shard_manifest, digest, start, end, extraction, expected,
                        load_sha256=snapshot["load_sha256"], source_range=source)
        return 0

    session, records, inventory, image_sha256 = prepare(args)
    result = {
        "schema": BUNDLE_SCHEMA, "image_sha256": image_sha256,
        "loaded_image": session.image.loaded_image,
        "inventory": inventory, "extraction": extract_linear(session, records).to_data(sparse=True),
    }
    args.output.write_text(encode(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
