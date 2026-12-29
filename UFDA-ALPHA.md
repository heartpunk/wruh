# UFDA renormalization alpha

This source-only integration base adds an Equanimity-backed linear extractor, explicit instruction inventory, selector validation, load binding, CAR shards and merge checks. The implementation lives in `extractor.linear` to keep the existing CFG modules and tests available. The existing license applies.

Build with the paired Equanimity alpha, Python 3.12 and the pinned angr environment. The runtime needs `IFRL_ANGR_ENVIRONMENT`, `AYXG_CAR_PYTHON`, and the Aspectlib directories in `WRUH_ASPECTLIB_PATH`. Run `bazel test //tests:linear_tests` and `bazel build //extractor:fresh_extract //extractor:merge_fresh`. Public module pins select the AYXG codec and Equanimity loader.

An instruction transition is local to a declared loaded image. Missing providers, undecoded ranges and unsupported semantics must be accounted for separately. A shard does not establish process closure or a correctness theorem. The alpha scope excludes workload catalogues, executable inputs, debug material and generated models. Darwin support is reviewed separately.
