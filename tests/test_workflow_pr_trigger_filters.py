from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = (
    ".github/workflows/android.yml",
    ".github/workflows/firecracker-kvm-qualification.yml",
)


class PullRequestWorkflowTriggerTests(unittest.TestCase):
    def test_stacked_feature_base_branches_receive_required_pr_qualification(self):
        for relative in WORKFLOWS:
            with self.subTest(workflow=relative):
                source = (ROOT / relative).read_text(encoding="utf-8")
                self.assertIn("  pull_request:", source)
                pull_request_section = source.split("  pull_request:", 1)[1].split("\npermissions:", 1)[0]
                self.assertIn("feat/**", pull_request_section)


if __name__ == "__main__":
    unittest.main()
