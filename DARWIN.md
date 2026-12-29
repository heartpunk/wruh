# AArch64 Darwin alpha

The linear extractor now obtains its instruction decoder, site identity and selection ranges from the loaded image. An A64 instruction is four bytes at an aligned address. An undecodable word remains explicit and selection can resume at the next aligned word. An AMD64 decoding failure keeps the previous unknown-length treatment.

## Reproduce

Use the paired Equanimity revision selected in `MODULE.bazel` and the environment described in [the alpha base](UFDA-ALPHA.md).

```sh
bazel test //tests:linear_tests
bazel build //extractor:fresh_extract //extractor:prepare_catalog
```

To prepare selectors, pass a thin Mach-O image as `--artifact`, a JSON settings file with `window_bytes` and `scope_bytes`, an empty output directory as `--catalog`, and `--catalog-name macho`. Choose explicit runtime inputs and `--closed-runtime` to keep resolution hermetic. The Bazel action `extract_shard` accepts each selector and the prepared load manifest. It checks the load identity before stepping. Selector validation checks image, architecture, mode, alignment, executable bytes and section boundaries.

## Evidence boundary

The round-trip test uses synthetic bytes. It includes an undecodable word between valid instructions, a trap, a return, and a system operation that must stay open. It rejects altered selectors and checks the serialized transitions. A file-backed catalogue with gaps is useful for local steps. It cannot justify merging unrelated process loads, assuming missing dynamic providers or claiming that a native suite passed. Dynamic loader state, authenticated pointers, the shared cache and kernel interactions need separate treatment.
