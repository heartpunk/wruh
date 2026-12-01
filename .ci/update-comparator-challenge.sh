#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

module=Wruh.FreshExtraction
theorem=$module.extract_bisimulation
challenge=.ci/comparator-challenge.ndjson
temporary=$(mktemp "$challenge.XXXXXXXX")
trap 'rm -f -- "$temporary"' EXIT

lake build "+$module"
# Include the quotient and primitive names used by Lean 4.36's Comparator.
lake env leanexport "$module" -- \
  Quot Quot.mk Quot.lift Quot.ind "$theorem" propext Classical.choice Quot.sound \
  Nat.add Nat.sub Nat.mul Nat.pow Nat.gcd Nat.div Nat.mod Nat.beq Nat.ble \
  Nat.land Nat.lor Nat.xor Nat.shiftLeft Nat.shiftRight String.ofList Char.ofNat \
  List eagerReduce Nat String String.mk Char optParam autoParam semiOutParam outParam \
  > "$temporary"
test -s "$temporary"
chmod 644 "$temporary"
mv -- "$temporary" "$challenge"
