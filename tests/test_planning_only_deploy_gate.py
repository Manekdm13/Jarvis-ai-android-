from pathlib import Path
import unittest


WORKFLOW = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "deploy-worker-planning.yml"


class PlanningOnlyWorkerDeployTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = WORKFLOW.read_text(encoding="utf-8")

    def test_manual_explicit_main_only_dispatch(self):
        self.assertIn("workflow_dispatch:", self.source)
        self.assertIn("default: false", self.source)
        self.assertIn("inputs.deploy_planning_only == true", self.source)
        self.assertIn("github.ref == 'refs/heads/main'", self.source)
        self.assertIn("github.actor == 'Manekdm13'", self.source)
        self.assertNotIn("\\n  push:", self.source)
        self.assertNotIn("\\n  pull_request:", self.source)

    def test_planning_rollout_has_no_automatic_push_or_commit_marker_path(self):
        self.assertNotIn("contains(github.event.head_commit.message, '[deploy-planning-only]')", self.source)
        self.assertNotIn('".github/workflows/deploy-worker-planning.yml"', self.source)
        self.assertNotIn('"worker/**"', self.source)
        self.assertNotIn("git rev-parse HEAD^2", self.source)


    def test_exact_source_must_be_merged_and_checks_pass(self):
        self.assertIn('commits/$SOURCE_REF/status', self.source)
        self.assertIn('item.context === "jarvis/trusted-static-review"', self.source)
        self.assertIn('trustedReviews[0].state !== "success"', self.source)
        self.assertIn("SOURCE_REF", self.source)
        self.assertIn("^[0-9a-f]{40}$", self.source)
        self.assertIn('git merge-base --is-ancestor "$SOURCE_REF" origin/main', self.source)
        for check in ("strict-review", "income-research-validation", "worker-typecheck", "build",
                      "emulator-smoke-test", "live-self-improvement-integration",
                      "firecracker-unit-tests", "guest-image-build"):
            self.assertIn('"' + check + '"', self.source)

    def test_recovery_bookmark_and_migrations_precede_worker_deploy(self):
        backup = self.source.index("Capture pre-migration D1 Time Travel recovery bookmark")
        migration = self.source.index("wrangler d1 migrations apply")
        schema = self.source.index("Verify planning and income ledgers exist")
        deployment = self.source.index("Deploy Worker with dedicated-host execution explicitly disabled")
        self.assertLess(backup, migration)
        self.assertLess(migration, schema)
        self.assertLess(schema, deployment)
        self.assertIn("wrangler d1 time-travel info jarvis-device-bridge", self.source)

    def test_host_execution_is_explicitly_disabled(self):
        deploy = self.source.index("Deploy Worker with dedicated-host execution explicitly disabled")
        self.assertIn('JARVIS_FIRECRACKER_HOST_QUALIFIED:false', self.source[deploy:])
        self.assertNotIn("JARVIS_FIRECRACKER_HOST_DEVICE_ID", self.source)
        self.assertIn("Host execution remains disabled.", self.source)

    def test_no_owner_or_host_credentials_are_fabricated(self):
        self.assertIn("${{ secrets.CLOUDFLARE_API_TOKEN }}", self.source)
        self.assertNotIn("JARVIS_OWNER_APPROVAL_PUBLIC_KEY_JWK=", self.source)
        self.assertNotIn("INCOME_OPERATOR_QUALIFICATION_PUBLIC_KEY_JWK=", self.source)

    def test_deployment_verifies_workflow_binding_and_resource(self):
        self.assertIn('binding.name === "MISSION_WORKFLOW"', self.source)
        self.assertIn('workflow.name === "jarvis-mission-coordinator"', self.source)
        self.assertIn("Host execution remains disabled.", self.source)


if __name__ == "__main__":
    unittest.main()
