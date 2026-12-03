"""Real AMD64 bytes survive instruction extraction and serialization."""
from __future__ import annotations

import hashlib
import itertools
import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from extractor.native_runtime import preload_libstdcxx

preload_libstdcxx()
import z3
from ayxg.codec import dumps, loads
from ayxg.expr import ArtifactError, TermSort, TypedExpr
from ayxg.z3 import declaration_variables, expr_from_z3, expr_to_z3

from extractor.artifact import Assignment, ExternalEffect, HandlerBinding, Target
from extractor.elf_fixture import PC, code_inventory, code_session
from extractor.fresh import FreshInstructions, extract_linear, linear_site_records



class InstructionOutcomesTest(unittest.TestCase):
    def test_unsupported_instruction_does_not_stop_extraction(self):
        raw = bytes.fromhex("90d9f590")
        with tempfile.TemporaryDirectory() as directory:
            session = code_session(directory, raw)
            records = linear_site_records(code_inventory(session, len(raw)), chunk_size=1, seed=0)
            extracted = extract_linear(session, records)
        result = FreshInstructions.from_data(json.loads(extracted.canonical_json()))
        self.assertEqual([site.id.value for site in result.unmodeled], [PC + 1])
        self.assertIn("Iop_PRem1F64", result.unmodeled[0].reason)
        self.assertEqual([site.id.value for site in result.occurrences], [PC, PC + 1, PC + 3])
        self.assertEqual({edge.source for edge in result.local_edges}, {PC, PC + 3})

    def test_sparse_wire_elides_identities_without_changing_transitions(self):
        dense, _, _, _ = self.extract("b878563412c3", [0, 5])
        wire = dense.to_data(sparse=True)
        self.assertEqual(wire["schema"], "wruh-fresh-instructions-v2")
        updates = wire["local_edges"][0]["summary"]["simultaneous_update"]
        self.assertEqual([assignment["name"] for assignment in updates], ["rax", "rip"])
        self.assertEqual(FreshInstructions.from_data(loads(dumps(wire))), dense)
        self.assertEqual(FreshInstructions.from_data(dense.to_data()), dense)

    def test_sparse_reader_checks_updates_before_restoring_identities(self):
        dense, _, _, _ = self.extract("b878563412c3", [0, 5])
        for mutator, message in (
            (lambda a: a.reverse(), "must follow declaration order"),
            (lambda a: a.append(dict(a[0])), "duplicate"),
            (lambda a: a[0].update(name="missing"), "undeclared slot"),
            (lambda a: a[0].update(value=TypedExpr.bool_lit(False).to_data()), "declared sort"),
            (lambda a: a[0].update(value=TypedExpr.at(9999, TermSort.bv(64)).to_data()),
             "expression variable"),
        ):
            with self.subTest(message=message):
                wire = dense.to_data(sparse=True)
                mutator(wire["local_edges"][0]["summary"]["simultaneous_update"])
                with self.assertRaisesRegex(ArtifactError, message):
                    FreshInstructions.from_data(wire)
        wire = dense.to_data()
        wire["local_edges"][0]["summary"]["simultaneous_update"].pop()
        with self.assertRaisesRegex(ArtifactError, "must cover every declaration"):
            FreshInstructions.from_data(wire)

    def test_sparse_reader_preserves_external_outputs(self):
        dense, _, _, _ = self.extract("b878563412c3", [0, 5])
        edge = dense.local_edges[0]
        state = {d.name: d for d in dense.declarations}
        summary = replace(
            edge.summary,
            simultaneous_update=tuple(a for a in edge.summary.simultaneous_update
                                      if a.name != "rax"),
            external_effect=ExternalEffect(
                HandlerBinding("opaque", "0" * 64),
                (Assignment("arg0", TypedExpr.var("rbx", state["rbx"].sort)),),
                (state["rax"],),
            ),
        )
        dense = replace(dense, local_edges=(replace(edge, summary=summary), *dense.local_edges[1:]))
        wire = dense.to_data(sparse=True)
        self.assertEqual(FreshInstructions.from_data(loads(dumps(wire))), dense)
        wire["local_edges"][0]["summary"]["simultaneous_update"].insert(
            0, Assignment("rax", TypedExpr.bv_lit(64, 0)).to_data()
        )
        with self.assertRaisesRegex(ArtifactError, "external outputs overlap"):
            FreshInstructions.from_data(wire)

    def solver_result(self, solver):
        result = solver.check()
        if result == z3.unknown:
            raise RuntimeError(f"INCOMPLETE solver result: {solver.reason_unknown()}")
        return result

    def assert_unsat(self, expression, label):
        solver = z3.Solver(ctx=expression.ctx)
        solver.set(timeout=5000)
        solver.add(expression)
        result = self.solver_result(solver)
        detail = solver.model() if result == z3.sat else ""
        self.assertEqual(result, z3.unsat, f"{label}: {result}: {detail}")

    def extract(self, code, offsets):
        """Decode a real function ending in RET, then round-trip its artifact."""
        raw = bytes.fromhex(code)
        with tempfile.TemporaryDirectory() as directory:
            session = code_session(directory, raw)
            digest = hashlib.sha256((Path(directory) / "instruction.so").read_bytes()).hexdigest()
            decoded = code_inventory(session, len(raw))
            records = linear_site_records(decoded, chunk_size=2, seed=7)
            extracted = extract_linear(session, records)
            serialized = json.loads(extracted.canonical_json())
            self.assertTrue(all("function_owners" not in item["origin"]
                                for item in serialized["occurrences"]))
            function = FreshInstructions.from_data(serialized)
        self.assertEqual([o.origin.canonical_address for o in function.occurrences],
                         [PC + offset for offset in offsets])
        self.assertEqual({edge.source for edge in function.local_edges},
                         {PC + offset for offset in offsets})
        for occurrence, start, stop in zip(function.occurrences, offsets, [*offsets[1:], len(raw)]):
            self.assertEqual(occurrence.origin.image_sha256, digest)
            self.assertEqual(occurrence.origin.instruction_bytes, raw[start:stop].hex())
        ctx = z3.Context()
        variables = declaration_variables(function.declarations, ctx)
        edges = [edge for edge in function.local_edges if edge.source == PC]
        return function, edges, variables, ctx

    def assert_state_contract(self, variables, ctx):
        # Frozen AMD64 backing-state contract, independently of the extractor's
        # declaration builder. A missing untouched register must not shrink both
        # the emitted assignments and this test's expected state unnoticed.
        bv64 = [
            "rax", "rcx", "rdx", "rbx", "rsp", "rbp", "rsi", "rdi", "r8", "r9",
            "r10", "r11", "r12", "r13", "r14", "r15", "d", "rip", "ac", "id", "fs",
            "sseround", "cr0", "cr2", "cr3", "cr4", "cr8", "k0", "k1", "k2", "k3",
            "k4", "k5", "k6", "k7", "fptag", "fpround", "fc3210", "cmstart", "cmlen",
            "nraddr", "gs", "ip_at_syscall",
        ]
        expected = {name: z3.BitVecSort(64, ctx) for name in bv64}
        expected.update({f"zmm{index}": z3.BitVecSort(512, ctx) for index in range(32)})
        expected["fpreg"] = z3.BitVecSort(512, ctx)
        expected.update({name: z3.BitVecSort(32, ctx) for name in ("ftop", "emnote")})
        expected.update({name: z3.BitVecSort(16, ctx) for name in
                         ("cs_seg", "ds_seg", "es_seg", "fs_seg", "gs_seg", "ss_seg")})
        expected.update({f"rflags_{name}": z3.BitVecSort(1, ctx) for name in
                         ("CF", "ZF", "SF", "OF", "PF", "AF")})
        expected["mem"] = z3.ArraySort(z3.BitVecSort(64, ctx), z3.BitVecSort(8, ctx))
        self.assertEqual({name: value.sort() for name, value in variables.items()},
                         expected, "state declaration contract")

    def check_relation(self, function, edges, variables, ctx, expected, *,
                       domain=None, ignored=frozenset()):
        """Expected tuples are (guard, target, changed state); all else is identity.

        Guards include the source PC. Within the stated domain their union is
        exact, each expected case has a SAT witness, and state equality holds.
        Outcomes feasible only outside that domain are not prescribed here.
        No expected guard or state is calculated from extracted output.
        """
        self.assert_state_contract(variables, ctx)
        domain = z3.BoolVal(True, ctx=ctx) if domain is None else domain
        convert = lambda expression: expr_to_z3(expression, variables, ctx)
        feasible = []
        for edge in edges:
            guard = convert(edge.summary.guard)
            solver = z3.Solver(ctx=ctx)
            solver.set(timeout=5000)
            solver.add(guard, domain)
            if self.solver_result(solver) == z3.sat:
                feasible.append((edge, guard))
        guards = [guard for _, guard in feasible]
        self.assertEqual(len(feasible), len(expected), "missing or extra outcome")
        self.assert_unsat(z3.And(domain, z3.Xor(
            z3.Or(*guards), z3.Or(*(case[0] for case in expected)))), "exact guard coverage")
        for left, right in itertools.combinations(guards, 2):
            self.assert_unsat(z3.And(domain, left, right), "overlapping outcomes")
        for guard, target, changes in expected:
            witness = z3.Solver(ctx=ctx)
            witness.set(timeout=5000)
            witness.add(guard, domain)
            self.assertEqual(self.solver_result(witness), z3.sat, "expected outcome has no witness")
            matching = []
            for edge, actual_guard in feasible:
                solver = z3.Solver(ctx=ctx)
                solver.set(timeout=5000)
                solver.add(domain, z3.Xor(guard, actual_guard))
                if self.solver_result(solver) == z3.unsat:
                    matching.append(edge)
            self.assertEqual(len(matching), 1, "missing exact expected guard")
            summary = matching[0].summary
            summary.validate(function.declarations)
            assignments = {item.name: convert(item.value) for item in summary.simultaneous_update}
            self.assertEqual(set(assignments), set(variables), "incomplete state update")
            expected_pc = PC if target == "error" else target
            if target == "error":
                self.assertEqual(summary.target.kind, "error", "wrong target kind")
            else:
                self.assertEqual(summary.target.kind, "address", "wrong target kind")
                self.assertEqual(summary.target.value, target, "wrong target address")
            self.assert_unsat(z3.And(guard, domain, convert(summary.mirrored_pc) != expected_pc),
                              "wrong mirrored PC")
            expected_state = {**variables, **changes, "rip": expected_pc}
            for name, actual in assignments.items():
                if name not in ignored:
                    self.assert_unsat(z3.And(guard, domain, actual != expected_state[name]),
                                      f"wrong {name} update")

    def test_oracle_rejects_missing_untouched_state(self):
        function, _, _, ctx = self.extract("b878563412c3", [0, 5])
        # Simulate a self-consistent but incomplete artifact: RBX is absent both
        # from declarations and from every update, and this instruction never
        # otherwise references it. The independent contract must reject it.
        corrupted = replace(
            function,
            declarations=tuple(d for d in function.declarations if d.name != "rbx"),
            local_edges=tuple(replace(edge, summary=replace(
                edge.summary, simultaneous_update=tuple(
                    item for item in edge.summary.simultaneous_update if item.name != "rbx")))
                for edge in function.local_edges),
        )
        corrupted = FreshInstructions.from_data(json.loads(corrupted.canonical_json()))
        variables = declaration_variables(corrupted.declarations, ctx)
        edges = [edge for edge in corrupted.local_edges if edge.source == PC]
        with self.assertRaisesRegex(AssertionError, "state declaration contract"):
            self.check_relation(corrupted, edges, variables, ctx,
                                [(variables["rip"] == PC, PC + 5, {"rax": 0x12345678})])

    def test_oracle_rejects_corrupted_semantics(self):
        function, edges, v, ctx = self.extract("a4c3", [0, 1])
        memory = z3.Store(v["mem"], v["rdi"], z3.Select(v["mem"], v["rsi"]))
        expected = [
            (z3.And(v["rip"] == PC, v["d"] == direction), PC + 1,
             {"rsi": v["rsi"] + direction, "rdi": v["rdi"] + direction, "mem": memory})
            for direction in (1, -1)
        ]
        original = edges[0]

        def changed_update(name, value):
            return replace(original.summary, simultaneous_update=tuple(
                replace(item, value=value) if item.name == name else item
                for item in original.summary.simultaneous_update))

        corruptions = [
            ("wrong target address", replace(original.summary, target=Target("address", PC + 2))),
            # Both sides catch a mistaken one-sided comparison in the checker.
            ("wrong mirrored PC", replace(original.summary, mirrored_pc=TypedExpr.bv_lit(64, PC))),
            ("wrong mirrored PC", replace(original.summary, mirrored_pc=TypedExpr.bv_lit(64, PC + 2))),
            ("wrong rbx update", changed_update("rbx", TypedExpr.bv_lit(64, 0))),
            ("wrong mem update", changed_update("mem", TypedExpr.var("mem", TermSort.array(64, 8)))),
        ]
        for label, summary in corruptions:
            with self.subTest(corruption=label):
                corrupted = replace(function, local_edges=tuple(
                    replace(edge, summary=summary) if edge.id == original.id else edge
                    for edge in function.local_edges))
                corrupted = FreshInstructions.from_data(json.loads(corrupted.canonical_json()))
                actual = [edge for edge in corrupted.local_edges if edge.source == PC]
                with self.assertRaisesRegex(AssertionError, label):
                    self.check_relation(corrupted, actual, v, ctx, expected)

    def test_oracle_scopes_guards_and_outcome_count_to_domain(self):
        function, edges, v, ctx = self.extract("b878563412c3", [0, 5])
        outside = v["rbx"] != 0
        original = edges[0]
        # A hypothetical provider may have different guards and extra outcomes
        # outside our supported domain. Neither constrains this bounded oracle.
        widened = replace(original, summary=replace(original.summary,
            guard=expr_from_z3(z3.Or(v["rip"] == PC, outside))))
        extra = replace(original, id=replace(original.id, outcome=replace(original.id.outcome, value=1)),
            summary=replace(original.summary, guard=expr_from_z3(outside)))
        self.check_relation(function, [widened, extra], v, ctx,
                            [(v["rip"] == PC, PC + 5, {"rax": 0x12345678})],
                            domain=v["rbx"] == 0)

    def test_eax_write_zero_extends_and_preserves_other_state(self):
        function, edges, v, ctx = self.extract("b878563412c3", [0, 5])
        self.check_relation(function, edges, v, ctx,
                            [(v["rip"] == PC, PC + 5, {"rax": 0x12345678})])

    def test_partial_register_write_preserves_other_bits(self):
        function, edges, v, ctx = self.extract("b47fc3", [0, 2])
        expected_rax = (v["rax"] & 0xffffffffffff00ff) | 0x7f00
        self.check_relation(function, edges, v, ctx,
                            [(v["rip"] == PC, PC + 2, {"rax": expected_rax})])

    def test_conditional_branch_retains_both_feasible_targets(self):
        # JE +2; NOP; NOP; RET: both arms have real decoded instructions.
        function, edges, v, ctx = self.extract("74029090c3", [0, 2, 3, 4])
        self.check_relation(function, edges, v, ctx, [
            (z3.And(v["rip"] == PC, v["rflags_ZF"] == 1), PC + 4, {}),
            (z3.And(v["rip"] == PC, v["rflags_ZF"] == 0), PC + 2, {}),
        ])

    def test_division_retains_normal_and_zero_divisor_fault(self):
        function, edges, v, ctx = self.extract("f7f1c3", [0, 2])  # DIV ECX
        eax, edx, ecx = (z3.Extract(31, 0, v[name]) for name in ("rax", "rdx", "rcx"))
        # EDX=0 excludes quotient overflow, which this provider does not model.
        # DIV's arithmetic flags are undefined and have no preservation oracle.
        ignored = frozenset(f"rflags_{name}" for name in ("CF", "PF", "AF", "ZF", "SF", "OF"))
        numerator = z3.Concat(edx, eax)
        divisor = z3.ZeroExt(32, ecx)
        self.check_relation(function, edges, v, ctx, [
            (z3.And(v["rip"] == PC, ecx == 0), "error", {}),
            (z3.And(v["rip"] == PC, ecx != 0), PC + 2, {
                "rax": z3.ZeroExt(32, z3.Extract(31, 0, z3.UDiv(numerator, divisor))),
                "rdx": z3.ZeroExt(32, z3.Extract(31, 0, z3.URem(numerator, divisor))),
            }),
        ], domain=edx == 0, ignored=ignored)

    def test_movsb_retains_both_directions_and_exact_memory_store(self):
        function, edges, v, ctx = self.extract("a4c3", [0, 1])
        memory = z3.Store(v["mem"], v["rdi"], z3.Select(v["mem"], v["rsi"]))
        self.check_relation(function, edges, v, ctx, [
            (z3.And(v["rip"] == PC, v["d"] == direction), PC + 1,
             {"rsi": v["rsi"] + direction, "rdi": v["rdi"] + direction, "mem": memory})
            for direction in (1, -1)
        ])

    def check_rounding_store(self, code, length, selector, shift, fixed_bits, size):
        function, edges, v, ctx = self.extract(code + "c3", [0, length])
        cases = []
        for mode in range(4):
            # VEX's supported control-word representation: masked exceptions,
            # with only the rounding selector varying. Compare the entire array,
            # including untouched neighboring bytes, not just the stored value.
            value = fixed_bits | (mode << shift)
            memory = v["mem"]
            for offset in range(size):
                memory = z3.Store(memory, v["rdi"] + offset,
                                  z3.BitVecVal((value >> (8 * offset)) & 0xff, 8, ctx=ctx))
            cases.append((z3.And(v["rip"] == PC, v[selector] == mode), PC + length,
                          {"mem": memory}))
        self.check_relation(function, edges, v, ctx, cases)

    def test_stmxcsr_retains_all_four_rounding_selectors(self):
        self.check_rounding_store("0fae1f", 3, "sseround", 13, 0x1f80, 4)

    def test_fnstcw_retains_all_four_rounding_selectors(self):
        self.check_rounding_store("d93f", 2, "fpround", 10, 0x037f, 2)

    def test_fincstp_partitions_low_bits_without_losing_high_bits(self):
        function, edges, v, ctx = self.extract("d9f7c3", [0, 2])
        self.check_relation(function, edges, v, ctx, [
            (z3.And(v["rip"] == PC, (v["ftop"] & 7) == slot), PC + 2,
             {"ftop": v["ftop"] + 1})
            for slot in range(8)
        ])


if __name__ == "__main__":
    unittest.main()
