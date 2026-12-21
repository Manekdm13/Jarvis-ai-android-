from pathlib import Path
import re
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
            "json_valid(k.public_key_jwk) = 1",
            "json_type(k.public_key_jwk, '$.kty') = 'text'",
            "json_extract(k.public_key_jwk, '$.kty') = 'EC'",
            "json_extract(k.public_key_jwk, '$.crv') = 'P-256'",
            "json_type(k.public_key_jwk, '$.x') = 'text'",
            "json_type(k.public_key_jwk, '$.y') = 'text'",
            "length(json_extract(k.public_key_jwk, '$.x')) = 43",
            "length(json_extract(k.public_key_jwk, '$.y')) = 43",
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

    def test_production_hostname_is_verified_before_migrations_with_workers_dev_fallback(self):
        preflight = self.source.index("Verify production gateway hostname before migrations")
        migration = self.source.index("Capture pre-migration D1 Time Travel bookmark")
        deployment = self.source.index("npx wrangler deploy")
        self.assertLess(preflight, migration)
        self.assertLess(migration, deployment)
        preflight_source = self.source[preflight:migration]
        for required in (
            "JARVIS_PRODUCTION_GATEWAY_URL",
            "/accounts/$CLOUDFLARE_ACCOUNT_ID/workers/subdomain",
            "/workers/scripts/$CLOUDFLARE_SCRIPT_NAME/subdomain",
            "response.result?.enabled !== true",
            'if [[ -n "${JARVIS_PRODUCTION_GATEWAY_URL:-}" ]]',
            'hostname.endsWith(".workers.dev")',
            'const isIp = hostname.includes(\":\") || /^[0-9.]+$/.test(hostname);',
            "/workers/domains",
            "domain.hostname?.toLowerCase() === hostname",
            "domain.service === service",
            "domain.enabled === true",
            'GATEWAY_ORIGIN="https://$CLOUDFLARE_SCRIPT_NAME.$SUBDOMAIN.workers.dev"',
            'echo "origin=$GATEWAY_ORIGIN" >> "$GITHUB_OUTPUT"',
        ):
            with self.subTest(required=required):
                self.assertIn(required, preflight_source)
        self.assertNotIn("Set the GitHub Actions variable JARVIS_PRODUCTION_GATEWAY_URL", preflight_source)

    def test_post_deploy_health_uses_the_preflight_verified_custom_origin(self):
        deployment = self.source.index("npx wrangler deploy")
        health = self.source.index("Verify deployed gateway public health endpoint after rollout")
        self.assertLess(deployment, health)
        health_end = self.source.find("      - name:", health + 10)
        if health_end < 0:
            health_end = len(self.source)
        health_source = self.source[health:health_end]
        self.assertIn("steps.verify_production_gateway_hostname.outputs.origin", health_source)
        self.assertIn('value.ok === true', health_source)
        self.assertIn('value.service === "JARVIS AI Gateway"', health_source)
        self.assertIn('value.checks?.device_db === "ok"', health_source)
        self.assertIn("HEALTH_OK", health_source)
        self.assertIn("sleep 5", health_source)
        self.assertIn("verified gateway /health endpoint", health_source)

    @staticmethod
    def _is_destructive_migration_statement(statement):
        return bool(re.match(
            r"(?is)^\s*(DROP\b|DELETE\s+FROM\b|UPDATE\b|TRUNCATE\b|"
            r"ALTER\s+TABLE\s+[^\s]+\s+(?:DROP|RENAME)\b)",
            statement,
        ))

    @staticmethod
    def _split_sql_statements(sql):
        statements = []
        current = []
        in_single_quote = False
        index = 0
        while index < len(sql):
            character = sql[index]
            if character == "'":
                current.append(character)
                if in_single_quote and index + 1 < len(sql) and sql[index + 1] == "'":
                    current.append(sql[index + 1])
                    index += 2
                    continue
                in_single_quote = not in_single_quote
            elif character == ";" and not in_single_quote:
                statement = "".join(current).strip()
                if statement:
                    statements.append(statement)
                current = []
            else:
                current.append(character)
            index += 1
        trailing = "".join(current).strip()
        if trailing:
            statements.append(trailing)
        return statements

    def test_pending_device_bridge_migrations_are_additive_only(self):
        root = WORKFLOW.parents[2]
        migration_dir = root / "worker" / "migrations" / "device-bridge"
        migrations = (
            "0006_income_artifacts.sql",
            "0007_canonical_missions.sql",
            "0008_owner_action_approvals.sql",
        )
        allowed_prefixes = (
            "CREATE TABLE IF NOT EXISTS ",
            "CREATE INDEX IF NOT EXISTS ",
        )
        for filename in migrations:
            sql_file = migration_dir / filename
            self.assertTrue(sql_file.is_file(), f"Missing pending migration: {filename}")
            source = "\n".join(
                line for line in sql_file.read_text(encoding="utf-8").splitlines()
                if not line.strip().startswith("--")
            )
            statements = self._split_sql_statements(source)
            self.assertTrue(statements, f"Migration {filename} contains no SQL statements.")
            for statement in statements:
                normalized = " ".join(statement.split()).upper()
                with self.subTest(migration=filename, statement=normalized[:120]):
                    additive_alter = normalized.startswith("ALTER TABLE ") and " ADD COLUMN " in normalized
                    additive_create = normalized.startswith(allowed_prefixes)
                    self.assertTrue(
                        additive_alter or additive_create,
                        f"Pending production migration contains a non-additive statement: {normalized}",
                    )
                    self.assertFalse(
                        self._is_destructive_migration_statement(normalized),
                        f"Pending production migration contains a destructive statement: {normalized}",
                    )

    def test_migration_guard_detects_destructive_sql_statement_starts(self):
        destructive = (
            "DROP TABLE example",
            "DELETE FROM example",
            "UPDATE example SET value = 1",
            "ALTER TABLE example RENAME TO renamed",
            "ALTER TABLE example DROP COLUMN value",
            "TRUNCATE TABLE example",
        )
        for statement in destructive:
            with self.subTest(statement=statement):
                self.assertTrue(self._is_destructive_migration_statement(statement))

        additive = (
            "CREATE TABLE IF NOT EXISTS child (parent_id TEXT REFERENCES parent(id) ON DELETE CASCADE)",
            "CREATE INDEX IF NOT EXISTS idx_child_parent ON child(parent_id)",
            "ALTER TABLE parent ADD COLUMN description TEXT",
        )
        for statement in additive:
            with self.subTest(statement=statement):
                self.assertFalse(self._is_destructive_migration_statement(statement))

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
