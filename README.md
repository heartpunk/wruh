# Wruh

## human overview

tl;dr: it extracts [ayxg](https://github.com/heartpunk/ayxg) models, which are represented as symbolic transition systems. the extraction has been proven to yield models bisimilar to the emulation of the symex engine provided, conditional on the engine satisfying fairly standard definitions of symex per the literature. exact requirements are stated in the theorems, but are intended to be consistent with [Voogd et al., “Denotational Semantics for Symbolic Execution”](https://doi.org/10.1007/978-3-031-47963-2_22) ([one of the author's bibliography entries, which links to a preprint!](https://ebjohnsen.org/publication/23-ictac/)) and [the Rocq formalization thereof](https://github.com/Aqissiaq/ICTAC-DenotSymbEx/tree/submission).

ayxg models give a few useful affordances:

- you can backwards slice and compose to get an smt-lib translation of any straight line execution path of the binary
- you can prove over 'em in lean, as there's a lean embedding
- the lean embedding has a region algebra if ur into that

CFG recovery is not a focus of this project. We don’t have a new approach to contribute there, and you know better than we do what your analysis needs. If you need a CFG, generate it separately with a purpose-built tool such as angr and collate the results yourself.

## ai generated shit

### Proven correspondence

`Wruh.FreshExtraction.Adapter.reference` is an idealized, source-indexed `SymbolicTransitionSystem Unit Γ Edge`. Its symbolic executor returns successors that retain both the original edge label and the complete composed QF_ABV guard/update step. `SymexLaws` states the exact contract: for each edge label and complete source/target environment, a returned successor denotes a transition precisely when that labeled transition belongs to the reference system.

`extract_bisimulation` proves a label-sensitive strong bisimulation between the extracted system and the reference system. It matches the exact original edge label and relates the complete `Config Unit Γ` states. `Unit` is the structural control component; machine control such as the program counter and error flags lives in the ordinary typed environment `Γ`. `OutcomeLaws` can additionally require each retained edge's site, target, fault/recovery event, and error-state update to agree with those environment fields. `extract_bisimulation_and_outcomes` combines that state/outcome contract with the bisimulation.

`Wruh.AyxgSymex` proves the adapter laws for AYXG's source-indexed QF_ABV transition systems. The theorem is about this idealized provider contract; the concrete Equanimity backend must satisfy this contract for the result to apply. Both WRUH entry points use its public image loader and one-instruction step. WRUH selects decoded sites and assembles the AYXG transitions.

`Wruh.FreshTransform` has a separate job: it closes ordered temporary reads and constructs the guarded simultaneous update used by extraction. Its local denotation theorem is distinct from the transition-system bisimulation.

### Local Bazel extraction for stock Lua

On x86_64 NixOS, run `nix develop --command scripts/extract-lua` to produce
`bazel-bin/lua/lua.car`. The stock Lua input is pinned independently of the
Equanimity backend. The defaults extract instruction starts from the first
1,024 bytes of the executable span in 256-byte object-relative windows.
Override them with `--//extractor:lua_scope_bytes=2048` and
`--//extractor:lua_window_bytes=512` after `scripts/extract-lua`.

The script prepares the catalog before Bazel analyzes the extraction graph.
Each extraction action reads the ELF and its own selector and writes a
standalone CARv1 archive with one shard. The catalog separately packages its
loaded image and decode report. The merge checks each shard's cataloged range,
site count and exact ordered-site digest, checks the CAR root against the
producer manifest, then bulk-copies the original CAR sections. It does not
decode expressions or recompute payload hashes.

The merged CARv1 file can be imported using standard IPLD tools, for example
`ipfs dag import bazel-bin/lua/lua.car`. Its DAG-CBOR root has schema
`wruh-fresh-bundle-car-v1`, with a `metadata` link and an address-ordered
`shards` list of links. Follow `/ipfs/<root-cid>/shards/0/payload` with
`ipfs dag resolve`; pass the resolved CID to `ipfs cat` to get a standard
UnixFS file containing the original shard AYXG JSON. Each shard root holds
its object-relative range and coverage counts. Similarly,
`/ipfs/<root-cid>/metadata/payload` resolves to the loaded-image and decode
metadata file. References to expression nodes are local to each shard.
Serial Python and Lean extraction still write AYXG JSON, not CAR.

### BuildBuddy worker image

The **Publish BuildBuddy worker image** workflow runs on changes to the
locked image recipe and can be dispatched manually. It publishes the
Nix-built worker to GHCR with short-lived workflow credentials.
Same-repository PRs get a PR-number and commit tag. Fork PRs do not publish.
The workflow summary records the immutable digest. It does not run Lua.

To run the full stock Lua regression on demand from x86_64 NixOS, set
`WRUH_BUILDBUDDY_IMAGE` to that GHCR digest, and configure your BuildBuddy
headers in your Bazel user configuration:

```sh
nix develop --command scripts/extract-lua \
  --config=buildbuddy --//extractor:lua_scope_bytes=0 \
  --//extractor:lua_window_bytes=2048
```

This uses up to 80 concurrent Bazel jobs and has no local fallback. The merge
checks that the output contains precisely the cataloged occurrences.
“Full” means every site the whole-image decoder returns. The output still
reports unresolved and unexamined intervals separately.

For a local worker-image check on x86_64 NixOS before publishing:

```sh
archive=$(nix build --no-link --print-out-paths .#buildbuddyWorkerImage)
podman load -i "$archive"
podman run --rm --network=none --user 0:0 --entrypoint /usr/bin/env \
  wruh-buildbuddy-worker:runtime -i PATH=/bin:/usr/bin python3 -c 'import angr, pyvex, z3'
```

This recipe does not need a registry login or a BuildBuddy account. The
worker image contains the flake's Python and native library closure, not
the application or the Lua artifact; Bazel supplies those action inputs.
