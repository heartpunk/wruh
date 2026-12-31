#!/usr/bin/env bash
set -euo pipefail

exec bash "${IFRL_CI_ROOT:?}/ci/bazel-coverage.sh" --build_python_zip=false \
  --instrumentation_filter='^//(extractor|tools)(:|/)' //tests:python_tests
