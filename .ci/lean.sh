#!/usr/bin/env bash
set -euo pipefail

# Coverage owns //tests:python_tests. The parity target runs the Lean case
# against this invocation's Bazel-built extractor.
exec ifrl-bazel test --nobuild_tests_only --build_python_zip=false -- //... -//tests:python_tests
