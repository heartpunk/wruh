"""Compare HLT fault edges in the declaration context shared by both encodings."""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from ayxg.codec import loads
from ayxg.expr import Declaration, TermSort, TypedExpr
from ayxg.substitution import substitute_exprs

from extractor.elf_fixture import elf_fixture
from extractor.fresh import FreshFunction


def positional_roots(declarations, roots):
    positions = {d.name: TypedExpr.at(i, d.sort) for i, d in enumerate(declarations)}
    return substitute_exprs(roots, positions)


class FaultEdgeParity(unittest.TestCase):
    def test_wrong_register_is_distinguishable(self):
        bv64 = TermSort.bv(64)
        declarations = (Declaration("rax", bv64), Declaration("rip", bv64))
        expected = positional_roots(declarations, (TypedExpr.var("rip", bv64),))
        self.assertEqual(expected, (TypedExpr.at(1, bv64),))
        self.assertNotEqual(expected, (TypedExpr.at(0, bv64),))

    def check_hlt(self, command, **extra_environment):
        with tempfile.TemporaryDirectory() as directory:
            binary = Path(directory) / "fixture.so"
            output = Path(directory) / "bundle.json"
            elf_fixture(binary, code=b"\xf4")
            env = dict(os.environ, WRUH_PYTHON=sys.executable, **extra_environment)
            env["PYTHONPATH"] = os.pathsep.join(str(Path(p).absolute()) for p in sys.path if p)
            subprocess.run([*command, "--artifact", str(binary), "--root", "fixture",
                            "--root-only", "--output", str(output)], env=env, check=True)
            record, = loads(output.read_text())["functions"]

        function = FreshFunction.from_data(record)
        edge, = function.local_edges
        self.assertEqual(edge.source, function.entry)
        self.assertEqual((edge.jumpkind, edge.fault_kind, edge.summary.target.kind),
                         ("Ijk_SigTRAP", "general_protection", "error"))
        pc = TypedExpr.bv_lit(64, function.entry)
        rip = TypedExpr.var("rip", pc.sort)
        guard = TypedExpr.conjoin(TypedExpr.equal(pc, rip), TypedExpr.bool_lit(True))
        declarations = function.declarations
        assignments = edge.summary.simultaneous_update
        self.assertEqual([a.name for a in assignments], [d.name for d in declarations])
        # HLT preserves every other register and memory, and reports the faulting PC.
        updates = [pc if d.name == "rip" else TypedExpr.var(d.name, d.sort) for d in declarations]
        expected = (guard, pc, *updates)
        actual = (edge.summary.guard, edge.summary.mirrored_pc, *(a.value for a in assignments))
        self.assertEqual(positional_roots(declarations, actual), positional_roots(declarations, expected))

    def test_python_hlt(self):
        self.check_hlt([sys.executable, "-m", "extractor.extract_cli"])

    @unittest.skipUnless(os.environ.get("WRUH_LEAN_EXE") or os.environ.get("WRUH_LEAN_RLOCATION"), "requires built Lean extractor")
    def test_lean_hlt(self):
        if location := os.environ.get("WRUH_LEAN_RLOCATION"):
            import ayxg

            ayxg_source = str(Path(ayxg.__file__).absolute().parents[2])
            executable = Path(os.environ["TEST_SRCDIR"], location)
            self.check_hlt([str(executable)], WRUH_AYXG_SOURCE=ayxg_source)
        else:
            self.check_hlt([os.environ["WRUH_LEAN_EXE"]])


if __name__ == "__main__":
    # //tests:lean_fault_edge_parity_test must execute the Lean comparison.
    # The hermetic Python suite runs the other cases independently.
    if not (os.environ.get("WRUH_LEAN_RLOCATION") or os.environ.get("WRUH_LEAN_EXE")):
        raise SystemExit("Missing Bazel or local Lean extractor")
    unittest.main(defaultTest="FaultEdgeParity.test_lean_hlt")
