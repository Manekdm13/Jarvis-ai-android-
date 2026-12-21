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
            "worker-typecheck",
            "build",
            "emulator-smoke-test",
            "live-self-improvement-integration",
            "live-browser-run",
            "firecracker-unit-tests",
            "guest-image-build",
            "firecracker-kvm-vsock-smoke",
        ):
            with self.subTest(check=check):
                self.assertIn('"' + check + '"', self.source)
        self.assertIn('latest.conclusion !== "success"', self.source)

    def test_production_deploy_requires_a_qualified_paired_host_before_migrations(self):
        preflight = self.source.index("Verify production Firecracker host identity is qualified and paired")
        migration = self.source.index("wrangler d1 migrations apply")
        self.assertLess(preflight, migration)
        for requirement in (
            "JARVIS_FIRECRACKER_HOST_QUALIFIED",
            "JARVIS_FIRECRACKER_HOST_DEVICE_ID",
            "device_app_keys",
            "token_hash",
            "last_seen_at",
            "datetime('now', '-5 minutes')",
        ):
            with self.subTest(requirement=requirement):
                self.assertIn(requirement, self.source)

    def test_remote_migrations_are_applied_before_worker_deployment(self):
        migration = self.source.index("wrangler d1 migrations apply")
        deployment = self.source.index("npx wrangler deploy")
        self.assertLess(migration, deployment)

    def test_time_travel_recovery_bookmark_is_captured_before_remote_migrations(self):
        backup = self.source.index("Capture pre-migration D1 Time Travel bookmark")
        migration = self.source.index("wrangler d1 migrations apply")
        self.assertLess(backup, migration)
        self.assertIn("wrangler d1 time-travel info jarvis-device-bridge", self.source)
        self.assertIn("BOOKMARK", self.source)
        self.assertIn("GITHUB_STEP_SUMMARY", self.source)
        self.assertIn("time-travel restore jarvis-device-bridge --bookmark=", self.source)

    def test_owner_approval_income_and_pph_bindings_are_verified_before_remote_migrations(self):
        preflight = self.source.index("Verify owner approval, income qualification and PPH bindings")
        migration = self.source.index("wrangler d1 migrations apply")
        self.assertLess(preflight, migration)
        for binding in (
            "JARVIS_OWNER_APPROVAL_PUBLIC_KEY_JWK",
            "JARVIS_OWNER_APPROVAL_OWNER_ID",
            "JARVIS_OWNER_APPROVAL_SIGNING_KEY_ID",
            "INCOME_OPERATOR_QUALIFICATION_ATTESTATION",
            "INCOME_OPERATOR_QUALIFICATION_PUBLIC_KEY_JWK",
            "INCOME_OPERATOR_OWNER_ID",
            "INCOME_OPERATOR_QUALIFICATION_ISSUER_ID",
            "INCOME_OPERATOR_QUALIFICATION_SIGNING_KEY_ID",
            "PPH_API_KEY",
        ):
            with self.subTest(binding=binding):
                self.assertIn('"' + binding + '"', self.source)
        self.assertIn("const requiredSecretNames = [", self.source)
        for secret in (
            "JARVIS_OWNER_APPROVAL_PUBLIC_KEY_JWK",
            "INCOME_OPERATOR_QUALIFICATION_ATTESTATION",
            "INCOME_OPERATOR_QUALIFICATION_PUBLIC_KEY_JWK",
            "PPH_API_KEY",
        ):
            with self.subTest(secret=secret):
                self.assertIn('"' + secret + '"', self.source)
        self.assertIn('secret_text', self.source)
        self.assertIn("const requiredPlainTextNames = [", self.source)
        for binding in (
            "JARVIS_OWNER_APPROVAL_OWNER_ID",
            "JARVIS_OWNER_APPROVAL_SIGNING_KEY_ID",
            "INCOME_OPERATOR_OWNER_ID",
            "INCOME_OPERATOR_QUALIFICATION_ISSUER_ID",
            "INCOME_OPERATOR_QUALIFICATION_SIGNING_KEY_ID",
        ):
            with self.subTest(plain_text_binding=binding):
                self.assertIn('"' + binding + '"', self.source)
        self.assertIn('bindingByName.get(name)?.type !== "plain_text"', self.source)

    def test_cloudflare_token_is_only_read_from_actions_secret(self):
        self.assertIn("${{ secrets.CLOUDFLARE_API_TOKEN }}", self.source)
        self.assertNotIn("CLOUDFLARE_API_TOKEN=", self.source)

    def test_cloudflare_settings_values_are_stripped_before_node_preflight(self):
        self.assertIn("BINDINGS_META=", self.source)
        self.assertIn("SECRET_META=", self.source)
        self.assertIn("| {name, type}", self.source)
        self.assertNotIn("export SETTINGS_JSON SECRETS_JSON", self.source)

    def test_worker_deploy_is_blocked_until_all_migrated_tables_exist(self):
        migration = self.source.index("wrangler d1 migrations apply")
        schema_check = self.source.index("Verify migrated D1 schema before deploying gateway")
        deployment = self.source.index("npx wrangler deploy")
        self.assertLess(migration, schema_check)
        self.assertLess(schema_check, deployment)
        for table in (
            "income_artifacts",
            "jarvis_missions",
            "jarvis_mission_tasks",
            "jarvis_mission_events",
            "jarvis_mission_attempts",
            "jarvis_capabilities",
            "jarvis_mission_handoffs",
            "jarvis_mission_capability_evidence",
            "owner_action_approvals",
        ):
            with self.subTest(table=table):
                self.assertIn("'" + table + "'", self.source)

    def test_every_required_ci_check_name_is_a_real_workflow_job(self):
        root = WORKFLOW.parents[2]
        android = (root / ".github" / "workflows" / "android.yml").read_text(encoding="utf-8")
        firecracker = (root / ".github" / "workflows" / "firecracker-kvm-qualification.yml").read_text(encoding="utf-8")
        required_block = self.source.split("const required = [", 1)[1].split("];", 1)[0]
        required = [
            line.strip().strip('",')
            for line in required_block.splitlines()
            if line.strip().startswith('"')
        ]
        self.assertTrue(required, "The production required-check list must not be empty.")
        for check in required:
            with self.subTest(check=check):
                self.assertTrue(
                    f"  {check}:" in android or f"  {check}:" in firecracker,
                    f"Production deploy requires '{check}', but no current workflow defines that job.",
                )

    def test_deployment_verifies_attached_custom_domain_or_enabled_workers_dev_health(self):
        deployment = self.source.index("npx wrangler deploy")
        health = self.source.index("Verify deployed gateway public health endpoint on its verified production hostname")
        self.assertLess(deployment, health)
        for required in (
            "JARVIS_PRODUCTION_GATEWAY_URL",
            "/accounts/$CLOUDFLARE_ACCOUNT_ID/workers/subdomain",
            "/workers/scripts/$CLOUDFLARE_SCRIPT_NAME/subdomain",
            'response.result?.enabled !== true',
            "/workers/domains",
            "domain.hostname?.toLowerCase() === hostname",
            "domain.service === service",
            "domain.enabled === true",
            'url.protocol !== "https:"',
            'hostname.endsWith(".workers.dev")',
            'value.ok === true',
            'value.service === "JARVIS AI Gateway"',
            'value.checks?.device_db === "ok"',
            "const isIp",
            "workers.dev",
            "HEALTH_OK",
            "sleep 5",
        ):
            with self.subTest(required=required):
                self.assertIn(required, self.source)
        self.assertIn('GATEWAY_ORIGIN="https://$CLOUDFLARE_SCRIPT_NAME.$SUBDOMAIN.workers.dev"', self.source)
        self.assertIn("attached to the JARVIS gateway Worker", self.source)
        self.assertIn("verified gateway /health endpoint", self.source)

    def test_custom_gateway_domain_is_verified_and_workers_dev_fallback_is_supported(self):
        health_start = self.source.index("Verify deployed gateway public health endpoint on its verified production hostname")
        health_end = self.source.find("      - name:", health_start + 10)
        if health_end < 0:
            health_end = len(self.source)
        health_step = self.source[health_start:health_end]
        self.assertIn("url.protocol !== \"https:\"", health_step)
        self.assertIn("url.username || url.password", health_step)
        self.assertIn('const isIp = hostname.includes(\":\") || /^[0-9.]+$/.test(hostname);', health_step)
        self.assertIn('domain.hostname?.toLowerCase() === hostname', health_step)
        self.assertIn('domain.service === service', health_step)
        self.assertIn('domain.enabled === true', health_step)
        self.assertIn('GATEWAY_ORIGIN="https://$CLOUDFLARE_SCRIPT_NAME.$SUBDOMAIN.workers.dev"', health_step)
        self.assertIn('hostname.endsWith(".workers.dev")', health_step)
        self.assertIn("workers.dev", health_step)

    def test_active_acceptance_workflows_are_not_cancelled_by_followup_commits(self):
        root = WORKFLOW.parents[2]
        for name in ("android.yml", "direct-provider-routing.yml", "firecracker-kvm-qualification.yml"):
            workflow = (root / ".github" / "workflows" / name).read_text(encoding="utf-8")
            with self.subTest(workflow=name):
                self.assertIn("cancel-in-progress: false", workflow)

    def test_optional_provider_fallbacks_are_cost_gated_by_default(self):
        wrangler = (WORKFLOW.parents[2] / "worker" / "wrangler.toml").read_text(encoding="utf-8")
        self.assertIn('GROK_ENABLED = "false"', wrangler)
        self.assertIn('WORKERS_AI_ENABLED = "false"', wrangler)
        self.assertIn('WORKERS_AI_MODEL = "@cf/zai-org/glm-4.7-flash"', wrangler)
        self.assertNotIn("@cf/meta/llama-3.1-8b-instruct", wrangler)

    def test_deployment_source_contains_and_qualifies_the_host_broker(self):
        root = WORKFLOW.parents[2]
        broker = root / "sandbox" / "firecracker_host" / "host_broker.py"
        broker_tests = root / "tests" / "test_firecracker_host_broker.py"
        broker_unit = root / "sandbox" / "firecracker_host" / "systemd" / "jarvis-firecracker-broker.service"
        firecracker_workflow = (root / ".github" / "workflows" / "firecracker-kvm-qualification.yml").read_text(encoding="utf-8")
        worker_source = (root / "worker" / "src" / "index.ts").read_text(encoding="utf-8")
        android_dispatch = (root / "app" / "src" / "main" / "java" / "com" / "manekdm13" / "jarvis" / "JarvisDevicePairingClient.kt").read_text(encoding="utf-8")
        self.assertTrue(broker.is_file())
        self.assertTrue(broker_tests.is_file())
        self.assertTrue(broker_unit.is_file())
        self.assertIn("test_firecracker_host_*.py", firecracker_workflow)
        self.assertIn('"firecracker_execution"', worker_source)
        self.assertIn("validateFirecrackerExecutionPayload", worker_source)
        self.assertIn("dispatchDedicatedHost", android_dispatch)

    def test_self_improvement_fail_closed_gate_runs_without_staging_credentials(self):
        android = WORKFLOW.parents[2] / ".github" / "workflows" / "android.yml"
        source = android.read_text(encoding="utf-8")
        start = source.index("  live-self-improvement-integration:")
        end = source.index("\n  build:", start)
        job = source[start:end]
        self.assertIn(
            "if: github.event_name == 'pull_request' || github.event_name == 'push'",
            job,
        )
        self.assertIn("run: python3 scripts/test_live_self_improvement_gateway.py", job)
        self.assertIn("vars.JARVIS_RUN_LIVE_GATEWAY_SMOKE == 'true'", job)
        self.assertIn("vars.JARVIS_STAGING_GATEWAY_URL != ''", job)
        self.assertIn("vars.JARVIS_CI_DEVICE_ID != ''", job)
        self.assertIn('JARVIS_LIVE_GATEWAY_SMOKE: "1"', job)

    def test_manual_signed_apk_dispatch_runs_live_preflight_on_main(self):
        android = WORKFLOW.parents[2] / ".github" / "workflows" / "android.yml"
        source = android.read_text(encoding="utf-8")
        self.assertIn(
            "if: (github.event_name == 'push' && github.ref == 'refs/heads/main') || "
            "(github.event_name == 'workflow_dispatch' && github.ref == 'refs/heads/main')",
            source,
        )
        self.assertIn(
            "if: github.event_name == 'workflow_dispatch' && github.ref == 'refs/heads/main' && inputs.build_signed_apk == true",
            source,
        )
        self.assertIn(
            "needs: [worker-typecheck, build, emulator-smoke-test, live-browser-run]",
            source,
        )


if __name__ == "__main__":
    unittest.main()
