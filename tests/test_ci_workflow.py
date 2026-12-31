import re
import unittest
from pathlib import Path


class CiWorkflowTests(unittest.TestCase):
    def test_python_tests_use_pinned_development_shell(self):
        root = Path(__file__).parents[1]
        workflow = (root / ".github/workflows/baselines.yml").read_text(encoding="utf-8")
        coverage = (root / ".ci/python-coverage.sh").read_text(encoding="utf-8")
        flake = (root / "flake.nix").read_text(encoding="utf-8")
        pin = re.search(
            r"(?m)^    uses: heartpunk/ifrl/\.github/workflows/suite-baselines\.yml@([0-9a-f]{40})$",
            workflow,
        )
        self.assertIsNotNone(pin)
        self.assertIn(f"      baseline-ref: {pin.group(1)}", workflow.splitlines())
        self.assertIn("      python-nix-shell: '.'", workflow.splitlines())
        self.assertIn("      python-bazel: true", workflow.splitlines())
        self.assertIn('exec bash "${IFRL_CI_ROOT:?}/ci/bazel-coverage.sh"', coverage)
        self.assertIn("//tests:python_tests", coverage.split())
        self.assertIn('${ayxg.outPath}/python', flake)


if __name__ == "__main__":
    unittest.main()
