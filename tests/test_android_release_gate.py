from pathlib import Path
import unittest


WORKFLOW = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "release.yml"


class AndroidReleaseGateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = WORKFLOW.read_text(encoding="utf-8")

    def test_release_is_only_tag_push_or_manual_dispatch_from_main(self):
        self.assertIn("push:", self.source)
        self.assertIn('tags:', self.source)
        self.assertIn('"v*"', self.source)
        self.assertIn("workflow_dispatch:", self.source)
        self.assertIn("github.ref == 'refs/heads/main'", self.source)
        self.assertNotIn("\n  pull_request:", self.source)

    def test_release_source_must_be_a_tag_merged_into_main(self):
        self.assertIn("TAG_NAME", self.source)
        self.assertIn("git check-ref-format", self.source)
        self.assertIn("git merge-base --is-ancestor", self.source)
        self.assertIn("origin/main", self.source)
        self.assertIn("SOURCE_SHA", self.source)

    def test_current_production_checks_must_pass_before_signing_or_publishing(self):
        gate = self.source.index("Verify exact release source is merged and fully CI-qualified")
        signing = self.source.index("Validate signing secrets and prepare keystore")
        publishing = self.source.index("Publish APK as a GitHub release")
        self.assertLess(gate, signing)
        self.assertLess(signing, publishing)
        for check in (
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

    def test_release_requires_custom_gateway_domain_and_active_dedicated_host_before_signing(self):
        preflight = self.source.index("Verify custom production gateway and enrolled host before APK signing")
        signing = self.source.index("Validate signing secrets and prepare keystore")
        publishing = self.source.index("Publish APK as a GitHub release")
        self.assertLess(preflight, signing)
        self.assertLess(preflight, publishing)
        for required in (
            "JARVIS_PRODUCTION_GATEWAY_URL",
            "JARVIS_FIRECRACKER_HOST_DEVICE_ID",
            "JARVIS_FIRECRACKER_HOST_QUALIFIED",
            "/workers/domains",
            "domain.hostname?.toLowerCase() === hostname",
            "domain.service === service",
            "domain.enabled === true",
            "device_app_keys",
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
            "/health",
            'value.checks?.device_db === "ok"',
        ):
            with self.subTest(required=required):
                self.assertIn(required, self.source)

    def test_live_gateway_browser_gate_uses_custom_production_origin_and_d1_health(self):
        android = (WORKFLOW.parents[2] / ".github" / "workflows" / "android.yml").read_text(encoding="utf-8")
        lines = android.splitlines()
        start = lines.index("  live-browser-run:")
        end = next(
            (index for index in range(start + 1, len(lines))
             if lines[index].startswith("  ") and not lines[index].startswith("    ")),
            len(lines),
        )
        job = "\n".join(lines[start:end])
        self.assertIn("vars.JARVIS_PRODUCTION_GATEWAY_URL", job)
        self.assertIn('hostname.endsWith(".workers.dev")', job)
        self.assertIn('data.checks?.device_db !== \'ok\'', job)
        self.assertIn("/health", job)
        self.assertIn("/v1/health", job)
        self.assertNotIn("jarvis-ai-gateway.juttfaizan794.workers.dev", job)

    def test_release_apk_embeds_the_verified_custom_gateway_origin(self):
        preflight = self.source.index("Verify custom production gateway and enrolled host before APK signing")
        build = self.source.index("Build signed release APK")
        signing = self.source.index("Validate signing secrets and prepare keystore")
        self.assertLess(preflight, build)
        self.assertLess(signing, build)
        self.assertIn('echo "origin=$GATEWAY_ORIGIN" >> "$GITHUB_OUTPUT"', self.source)
        self.assertIn('GATEWAY_ORIGIN: ${{ steps.verify_production_gateway.outputs.origin }}', self.source)
        self.assertIn('-PjarvisGatewayUrl="$GATEWAY_ORIGIN"', self.source)
        build_config = self.source.index("Verify signed APK embeds the preflight-verified production gateway URL")
        verify_signature = self.source.index("Verify APK signature and package identity")
        self.assertLess(build, build_config)
        self.assertLess(build_config, verify_signature)
        self.assertIn('GATEWAY_ORIGIN: ${{ steps.verify_production_gateway.outputs.origin }}', self.source)
        self.assertIn('find app/build/generated/source/buildConfig/release -type f -name BuildConfig.java', self.source)
        self.assertIn('grep -Fq "JARVIS_DEFAULT_GATEWAY_URL = \\"$GATEWAY_ORIGIN\\";"', self.source)
        android = (WORKFLOW.parents[2] / "app" / "src" / "main" / "java" / "com" / "manekdm13" / "jarvis" / "MainActivity.kt").read_text(encoding="utf-8")
        self.assertNotIn("jarvis-ai-gateway.juttfaizan794.workers.dev", android)
        self.assertIn("BuildConfig.JARVIS_DEFAULT_GATEWAY_URL", android)
        gradle = (WORKFLOW.parents[2] / "app" / "build.gradle.kts").read_text(encoding="utf-8")
        self.assertIn("jarvisGatewayUrl", gradle)
        self.assertIn('buildConfigField("String", "JARVIS_DEFAULT_GATEWAY_URL"', gradle)

    def test_release_requires_live_worker_bindings_and_migrated_schema_before_signing(self):
        production = self.source.index("Verify live Worker bindings and D1 schema")
        signing = self.source.index("Validate signing secrets and prepare keystore")
        self.assertLess(production, signing)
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

    def test_cloudflare_values_are_stripped_before_release_preflight(self):
        self.assertIn("BINDINGS_META=", self.source)
        self.assertIn("SECRET_META=", self.source)
        self.assertIn("| {name, type}", self.source)
        self.assertNotIn("export SETTINGS_JSON SECRETS_JSON", self.source)

    def test_release_verifies_signature_and_package_identity_before_publishing(self):
        verify = self.source.index("Verify APK signature and package identity")
        publish = self.source.index("Publish APK as a GitHub release")
        self.assertLess(verify, publish)
        self.assertIn('find "$ANDROID_HOME/build-tools" -type f -name aapt', self.source)
        self.assertIn('find "$ANDROID_HOME/build-tools" -type f -name apksigner', self.source)
        self.assertIn('verify --verbose --print-certs', self.source)
        self.assertIn("package: name='com.manekdm13.jarvis'", self.source)
        self.assertIn('test "$VERSION_CODE" -ge 302', self.source)

    def test_release_workflow_has_only_required_read_and_release_permissions(self):
        self.assertIn("contents: write", self.source)
        self.assertIn("checks: read", self.source)
        self.assertIn("actions: read", self.source)
        self.assertNotIn("secrets: write", self.source)


if __name__ == "__main__":
    unittest.main()
