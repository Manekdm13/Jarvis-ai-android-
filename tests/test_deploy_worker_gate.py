from pathlib import Path
import unittest


WORKFLOW = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "deploy-worker.yml"


class ProductionWorkerDeployGateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = WORKFLOW.read_text(encoding="utf-8")

    def test_deployment_is_manual_and_explicitly_confirmed(self):
        self.assertIn("workflow_dispatch:", self.source)
        self.assertIn("default: false", self.source)
        self.assertIn("inputs.deploy_production == true", self.source)
        self.assertIn("github.ref == 'refs/heads/main'", self.source)
        self.assertNotIn("\n  push:", self.source)
        self.assertNotIn("\n  pull_request:", self.source)

    def test_source_must_be_an_exact_merged_commit(self):
        self.assertIn("SOURCE_REF", self.source)
        self.assertIn("^[0-9a-f]{40}$", self.source)
        self.assertIn('git merge-base --is-ancestor "$SOURCE_REF" origin/main', self.source)
        self.assertNotIn("ac5b26a549827972815e385601258947263b9941", self.source)

    def test_all_production_checks_are_required_to_succeed(self):
        for check in (
            "worker-validation",
            "worker-typecheck",
            "build",
            "emulator-smoke-test",
            "live-self-improvement-integration",
            "firecracker-unit-tests",
            "guest-image-build",
            "firecracker-kvm-vsock-smoke",
        ):
            with self.subTest(check=check):
                self.assertIn('"' + check + '"', self.source)
        self.assertIn('latest.conclusion !== "success"', self.source)

    def test_remote_migrations_are_applied_before_worker_deployment(self):
        migration = self.source.index("wrangler d1 migrations apply")
        deployment = self.source.index("npx wrangler deploy")
        self.assertLess(migration, deployment)

    def test_cloudflare_token_is_only_read_from_actions_secret(self):
        self.assertIn("${{ secrets.CLOUDFLARE_API_TOKEN }}", self.source)
        self.assertNotIn("CLOUDFLARE_API_TOKEN=", self.source)


if __name__ == "__main__":
    unittest.main()
