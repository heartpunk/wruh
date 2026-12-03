#!/usr/bin/env bash
set -euo pipefail
./scripts/bootstrap
lake env lean -DwarningAsError=true notes/fresh-transform-core/ProofAudit.lean
lake env lean -DwarningAsError=true notes/fresh-semantic-transport/ProofAudit.lean

WRUH_LEAN_EXE="$PWD/.lake/build/bin/wruh-fresh" ./scripts/wruh-env python3 -m pytest -q tests/test_fault_edge_parity.py
