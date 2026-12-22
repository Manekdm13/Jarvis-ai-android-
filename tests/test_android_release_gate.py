from pathlib import Path
import unittest


WORKFLOW = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "release.yml"


class AndroidReleaseGateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = WORKFLOW.read_text(encoding="utf-8")

    def test_release_requires_explicit_manual_dispatch_from_main(self):
        self.assertNotIn("\n  push:", self.source)
        self.assertIn("workflow_dispatch:", self.source)
        self.assertIn("confirm_release:", self.source)
        self.assertIn("type: boolean", self.source)
        self.assertIn("inputs.confirm_release == true", self.source)
        self.assertIn("inputs.tag_name != ''", self.source)
        self.assertIn("github.ref == 'refs/heads/main'", self.source)
        self.assertIn("github.actor == 'Manekdm13'", self.source)
        self.assertNotIn("\n  pull_request:", self.source)

    def test_default_release_tag_matches_current_android_version_floor(self):
        self.assertIn('default: "v0.3.3"', self.source)
        self.assertIn('test "$VERSION_CODE" -ge 302', self.source)

    def test_release_source_must_be_a_tag_merged_into_main(self):
        self.assertIn('commits/$SOURCE_SHA/status', self.source)
        self.assertIn('node scripts/jarvis_verify_trusted_review_status.mjs status.json', self.source)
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
            "strict-review",
            "worker-validation",
            "income-research-validation",
            "live-browser-run",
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


    def test_release_requires_upgrade_signer_continuity_with_previous_stable_release(self):
        continuity = self.source.index("Verify APK upgrade signer continuity")
        publish = self.source.index("Publish APK as a GitHub release")
        self.assertLess(continuity, publish)
        self.assertIn("gh release list --limit 50 --json tagName,isDraft,isPrerelease,publishedAt", self.source)
        self.assertIn("TARGET_TAG", self.source)
        self.assertIn("GH_TOKEN: ${{ github.token }}", self.source)
        self.assertIn("gh release download \"$PRIOR_TAG\"", self.source)
        self.assertIn("--pattern 'app-release.apk'", self.source)
        self.assertIn('test -s "$PRIOR_APK"', self.source)
        self.assertIn('PRIOR_CERT=', self.source)
        self.assertIn('NEW_CERT=', self.source)
        self.assertIn('test "$PRIOR_CERT" = "$NEW_CERT"', self.source)
        self.assertIn('PRIOR_VERSION_CODE=', self.source)
        self.assertIn('NEW_VERSION_CODE=', self.source)
        self.assertIn('test "$NEW_VERSION_CODE" -gt "$PRIOR_VERSION_CODE"', self.source)


if __name__ == "__main__":
    unittest.main()
