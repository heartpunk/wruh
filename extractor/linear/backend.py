"""WRUH's loaded Equanimity session and representation of its executable bytes."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import archinfo
from ayxg.expr import UnsupportedTheoryError, free_references
from equanimity import Equanimity, Image, LoadRequest, StepResult, UnsupportedInstructionError, instruction_ranges
from equanimity._state import Amd64AdapterError

from extractor.linear.instruction_inventory import Interval, Inventory, Span, inventory


@dataclass(frozen=True)
class Session:
    engine: Equanimity
    image: Image

    @classmethod
    def load(cls, artifact: Path, objects: Path | None = None, digest: str | None = None, *,
             runtime_files: tuple[Path, ...] | None = None, library_dirs: tuple[Path, ...] = (),
             strict_deps: bool = False,
             runtime_bindings: tuple[tuple[str, str], ...] = ()) -> Session:
        engine = Equanimity()
        request = LoadRequest(artifact=artifact, objects=objects, sha256=digest,
                              runtime_files=runtime_files, library_dirs=library_dirs,
                              strict_deps=strict_deps, runtime_bindings=runtime_bindings)
        return cls(engine, engine.load(request))

    @classmethod
    def from_arguments(cls, args, digest: str) -> Session:
        import json
        import sys
        manifest = getattr(args, "runtime_manifest", None)
        bindings = ()
        if manifest is not None:
            providers = json.loads(manifest.read_bytes())["libraries"]
            bindings = tuple((item["path"], item["sha256"]) for item in providers)
        files = getattr(args, "runtime_file", None)
        closed = files is not None or getattr(args, "closed_runtime", False)
        session = cls.load(args.artifact, args.objects, digest, runtime_bindings=bindings,
                           runtime_files=tuple(files or ()) if closed else None,
                           library_dirs=tuple(d.resolve() for d in getattr(args, "library_dir", ())),
                           strict_deps=getattr(args, "strict_deps", False))
        for edge in session.image.loaded_image["dependencies"]:
            if edge["provider"] is None:
                print(f"missing dependency {edge['name']} requested by {edge['requester']}", file=sys.stderr)
        return session

    def step(self, address: int) -> StepResult:
        try:
            result = self.engine.step(self.image, address)
        except (Amd64AdapterError, UnsupportedTheoryError) as exc:
            # The pinned Equanimity API converts unsupported VEX operations to
            # UnsupportedInstructionError, but its typed AMD64 adapter and
            # Z3-to-AYXG representation limits still escape directly.  Both
            # mean that this one site lacks a serializable semantic model;
            # preserve that gap without hiding unrelated failures.
            raise UnsupportedInstructionError(str(exc)) from exc
        expressions = [result.source_guard]
        for outcome in result.outcomes:
            expressions.extend((outcome.guard, outcome.target, *outcome.updates.values()))
        declared = {declaration.name: declaration.sort for declaration in self.image.declarations}
        invalid = []
        for ref, sort in free_references(expressions).items():
            actual = declared.get(ref) if isinstance(ref, str) else (
                self.image.declarations[ref].sort
                if isinstance(ref, int) and 0 <= ref < len(self.image.declarations)
                else None
            )
            if actual != sort:
                invalid.append(repr(ref))
        if invalid:
            # Equanimity occasionally exposes solver-local values (for example
            # the unconstrained result of an IN instruction) that are neither
            # architectural state nor a modeled external effect.  Such a term
            # cannot be serialized as a closed transition relation.
            raise UnsupportedInstructionError(
                "Equanimity result contains non-architectural free variables: "
                + ", ".join(sorted(invalid))
            )
        return result

    def inventory(self, exclusions: list[Interval], root: Path | None = None) -> Inventory:
        spans = []
        name = self.image.architecture["name"]
        for obj in self.image.loaded_image["objects"]:
            if root is not None and Path(obj["path"]).resolve() != root.resolve():
                continue
            for start, end in instruction_ranges(obj):
                segment = next(s for s in obj["segments"]
                               if s["address"] <= start < end <= s["address"] + s["size"])
                offset = start - segment["address"]
                data = bytes.fromhex(segment["bytes"][2 * offset:2 * (offset + end - start)])
                spans.append(Span(start, data, obj["sha256"], obj["mapped_base"]))
        if not spans:
            raise ValueError("no executable segments in the loaded object set")
        return inventory(spans, exclusions, archinfo.arch_from_id(name).capstone, architecture=name)
