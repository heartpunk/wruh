"""Arguments shared by the Python and Lean extraction entry points."""
from __future__ import annotations

import argparse
from pathlib import Path


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--artifact", type=Path, required=True)
    parser.add_argument("--objects", type=Path, help="explicit object-set JSON paths and base addresses")
    parser.add_argument("--strict-deps", action="store_true",
                        help="fail before extraction when an enumerable ELF dependency is missing")
    parser.add_argument("--library-dir", type=Path, action="append", default=[],
                        help="additional ELF search directory (repeatable)")
    parser.add_argument("--runtime-file", type=Path, action="append",
                        help="restrict resolution to the supplied ELF files (repeatable)")
    parser.add_argument("--runtime-manifest", type=Path,
                        help="bind original runtime paths to declared ELF inputs by SHA-256")
    parser.add_argument("--closed-runtime", action="store_true",
                        help="disable filesystem search even for an empty runtime file set")
    parser.add_argument("--root-only", action="store_true",
                        help="select only root instructions while resolving the entire runtime")
    parser.add_argument("--data-intervals", type=Path, help="JSON array of half-open start/end address objects")
    parser.add_argument("--chunk-size", type=int, default=256)
    parser.add_argument("--scope-bytes", type=int, help="limit instruction starts to this many bytes from each object’s first executable segment")
    parser.add_argument("--seed", type=int, default=0)
