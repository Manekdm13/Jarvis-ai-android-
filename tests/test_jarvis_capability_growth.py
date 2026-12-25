import hashlib
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1] / "scripts" / "jarvis_capability_growth.py"
SPEC = importlib.util.spec_from_file_location("jarvis_capability_growth_test", MODULE)
growth = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(growth)


class CapabilityGrowthTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / "registry"
        self.trusted = {"attestation_id": "firecracker-run-0001", "issuer": "jarvis-firecracker-sandbox"}
        self.engine = growth.CapabilityGrowthEngine(
            self.root,
            attestation_verifier=lambda value: value.get("issuer") == "jarvis-firecracker-sandbox"
            and value.get("attestation_id") == "firecracker-run-0001",
            approval_verifier=lambda reference, record: reference == "owner-approval-001"
            and record.get("name") == "browser-workflow",
            permission_verifier=lambda scope, granted: scope in granted,
        )
        self.artifact = hashlib.sha256(b"audited capability artifact").hexdigest()
        self.manifest = {
            "name": "browser-workflow",
            "version": "1.0.0",
            "description": "Read-only browser workflow adapter for public information retrieval.",
            "artifact_sha256": self.artifact,
            "required_scopes": ["browser:read"],
        }

    def tearDown(self):
        self.temp.cleanup()

    def research(self):
        self.engine.propose(self.manifest)
        return self.engine.record_research(
            "browser-workflow",
            summary="Official browser API documentation reviewed; supported read-only routes and limits recorded.",
            sources=["https://developer.example.com/browser"],
        )

    def attestation(self, **updates):
        value = {
            **self.trusted,
            "artifact_sha256": self.artifact,
            "result": "passed",
            "checks": ["unit-tests", "integration-tests", "security-policy"],
        }
        value.update(updates)
        return value

    def test_full_growth_lifecycle_requires_research_sandbox_and_external_scope_approval(self):
        self.research()
        with self.assertRaises(growth.CapabilityGrowthError):
            self.engine.promote("browser-workflow")
        validated = self.engine.record_validation("browser-workflow", attestation=self.attestation())
        self.assertEqual("validated", validated["status"])
        with self.assertRaises(growth.CapabilityGrowthError):
            self.engine.promote("browser-workflow")
        promoted = self.engine.promote("browser-workflow", owner_approval_ref="owner-approval-001")
        self.assertEqual("promoted", promoted["status"])
        self.assertFalse(promoted["promotion"]["permissions_granted"])
        with self.assertRaises(growth.CapabilityGrowthError):
            self.engine.resolve("browser-workflow", granted_scopes=[])
        resolved = self.engine.resolve("browser-workflow", granted_scopes=["browser:read"])
        self.assertEqual(self.artifact, resolved["artifact_sha256"])

    def test_untrusted_or_failed_sandbox_attestation_cannot_validate(self):
        self.research()
        with self.assertRaises(growth.CapabilityGrowthError):
            self.engine.record_validation("browser-workflow", attestation=self.attestation(issuer="model-generated"))
        with self.assertRaises(growth.CapabilityGrowthError):
            self.engine.record_validation("browser-workflow", attestation=self.attestation(result="failed"))
        with self.assertRaises(growth.CapabilityGrowthError):
            self.engine.record_validation("browser-workflow", attestation=self.attestation(artifact_sha256="0" * 64))

    def test_research_requires_credential_free_https_sources(self):
        self.engine.propose(self.manifest)
        for url in ("http://example.com/docs", "https://user:pass@example.com/docs", "file:///tmp/docs"):
            with self.subTest(url=url), self.assertRaises(growth.CapabilityGrowthError):
                self.engine.record_research(
                    "browser-workflow",
                    summary="Official documentation reviewed with implementation constraints and API limits.",
                    sources=[url],
                )

    def test_capability_without_external_scopes_can_be_promoted_after_validation(self):
        manifest = dict(self.manifest, name="local-calculator", required_scopes=[])
        self.engine.propose(manifest)
        self.engine.record_research(
            "local-calculator",
            summary="Arithmetic parser contract and deterministic local test requirements reviewed.",
            sources=["https://docs.python.org/3/library/ast.html"],
        )
        self.engine.record_validation(
            "local-calculator",
            attestation=self.attestation(artifact_sha256=manifest["artifact_sha256"]),
        )
        promoted = self.engine.promote("local-calculator")
        self.assertEqual("promoted", promoted["status"])
        self.assertEqual("not_required_no_external_scopes", promoted["promotion"]["approved_scope_reference"])


    def test_candidate_packaging_rejects_path_traversal_gap_id_before_writing_artifact(self):
        workspace = self.root.parent / "validated-workspace"
        (workspace / "scripts").mkdir(parents=True)
        (workspace / "tests").mkdir()
        source = workspace / "scripts" / "specialist.py"
        test_file = workspace / "tests" / "test_specialist.py"
        source.write_text("def run(): return 'validated'\\n", encoding="utf-8")
        test_file.write_text("def test_run(): assert True\\n", encoding="utf-8")
        files = ["scripts/specialist.py", "tests/test_specialist.py"]
        validated = {
            relative: hashlib.sha256((workspace / relative).read_bytes()).hexdigest()
            for relative in files
        }
        manifest = {
            "name": "specialist-path-bound",
            "version": "1.0.0",
            "description": "Candidate identifier must be validated before filesystem writes.",
            "required_scopes": [],
        }
        escaped_artifact = self.root.parent / "escaped-capability-artifact.zip"
        with self.assertRaisesRegex(growth.CapabilityGrowthError, "gap identifier is invalid"):
            self.engine.package_candidate(
                "../../escaped-capability-artifact", manifest=manifest, workspace=workspace,
                changed_files=files, expected_file_digests=validated,
            )
        self.assertFalse(escaped_artifact.exists())
        self.assertEqual([], self.engine.list_records())
        self.assertEqual([], list((self.root / "artifacts").glob("*.zip")))

    def test_candidate_retry_cannot_overwrite_a_previously_bound_artifact(self):
        gap = self.engine.identify_gap({
            "evaluation_id": "candidate-retry-integrity-001",
            "decision_type": "targeted_repair_or_quality_improvement",
            "objective": "Build and validate a bounded specialist capability.",
            "selected": {"target_id": "specialist-retry", "target": "Specialist retry"},
        })
        workspace = self.root.parent / "retry-workspace"
        (workspace / "scripts").mkdir(parents=True)
        (workspace / "tests").mkdir()
        source = workspace / "scripts" / "specialist.py"
        test_file = workspace / "tests" / "test_specialist.py"
        source.write_text("def run(): return 'original'\\n", encoding="utf-8")
        test_file.write_text("def test_run(): assert True\\n", encoding="utf-8")
        files = ["scripts/specialist.py", "tests/test_specialist.py"]
        validated = {
            relative: hashlib.sha256((workspace / relative).read_bytes()).hexdigest()
            for relative in files
        }
        manifest = {
            "name": "specialist-retry-integrity",
            "version": "1.0.0",
            "description": "A retry must preserve the original validated candidate artifact.",
            "required_scopes": [],
        }

        first = self.engine.package_candidate(
            gap["gap_id"], manifest=manifest, workspace=workspace,
            changed_files=files, expected_file_digests=validated,
        )
        artifact = self.root / "artifacts" / (gap["gap_id"] + ".zip")
        original_digest = hashlib.sha256(artifact.read_bytes()).hexdigest()
        self.assertEqual(original_digest, first["capability"]["artifact_sha256"])

        source.write_text("def run(): return 'changed-after-binding'\\n", encoding="utf-8")
        changed_digests = {
            relative: hashlib.sha256((workspace / relative).read_bytes()).hexdigest()
            for relative in files
        }
        with self.assertRaisesRegex(
            growth.CapabilityGrowthError, "already exists with different validated bytes"
        ):
            self.engine.package_candidate(
                gap["gap_id"], manifest=manifest, workspace=workspace,
                changed_files=files, expected_file_digests=changed_digests,
            )

        self.assertEqual(original_digest, hashlib.sha256(artifact.read_bytes()).hexdigest())
        self.assertEqual(original_digest, self.engine._read("specialist-retry-integrity")["artifact_sha256"])

    def test_candidate_packaging_rejects_bytes_not_present_in_validated_file_manifest(self):
        gap = self.engine.identify_gap({
            "evaluation_id": "candidate-byte-binding-001",
            "decision_type": "targeted_repair_or_quality_improvement",
            "objective": "Build and validate a bounded specialist capability.",
            "selected": {"target_id": "specialist", "target": "Specialist"},
        })
        workspace = self.root.parent / "validated-workspace"
        (workspace / "scripts").mkdir(parents=True)
        (workspace / "tests").mkdir()
        source = workspace / "scripts" / "specialist.py"
        test_file = workspace / "tests" / "test_specialist.py"
        source.write_text("def run(): return 'validated'\\n", encoding="utf-8")
        test_file.write_text("def test_run(): assert True\\n", encoding="utf-8")
        files = ["scripts/specialist.py", "tests/test_specialist.py"]
        validated = {
            relative: hashlib.sha256((workspace / relative).read_bytes()).hexdigest()
            for relative in files
        }
        manifest = {
            "name": "specialist-byte-bound",
            "version": "1.0.0",
            "description": "Candidate must package the exact bytes that passed validation.",
            "required_scopes": [],
        }
        source.write_text("def run(): return 'changed-after-validation'\\n", encoding="utf-8")
        with self.assertRaisesRegex(
            growth.CapabilityGrowthError, "differ from the independently validated workspace snapshot"
        ):
            self.engine.package_candidate(
                gap["gap_id"], manifest=manifest, workspace=workspace,
                changed_files=files, expected_file_digests=validated,
            )
        self.assertEqual([], self.engine.list_records())
        self.assertEqual("identified", self.engine.list_gaps()[0]["status"])

    def test_candidate_binding_requires_real_artifact_inside_approved_workspace(self):
        gap = self.engine.identify_gap({
            "evaluation_id": "candidate-test-001",
            "decision_type": "targeted_repair_or_quality_improvement",
            "objective": "Build the missing read-only browser workflow capability.",
            "selected": {"target_id": "browser", "target": "Browser specialist"},
        })
        workspace = self.root.parent / "workspace"
        workspace.mkdir()
        artifact = workspace / "browser_adapter.py"
        artifact.write_bytes(b"def read_public_page(url): return url\\n")
        digest = hashlib.sha256(artifact.read_bytes()).hexdigest()
        manifest = dict(self.manifest, artifact_sha256=digest)
        bound = self.engine.bind_candidate(
            gap["gap_id"], manifest=manifest, artifact_path=artifact, allowed_root=workspace
        )
        self.assertEqual("candidate_proposed", bound["gap"]["status"])
        self.assertEqual(digest, bound["capability"]["artifact_sha256"])
        self.assertEqual("proposed", bound["capability"]["status"])

    def test_candidate_binding_rejects_digest_mismatch_and_path_escape(self):
        gap = self.engine.identify_gap({
            "evaluation_id": "candidate-test-002",
            "decision_type": "targeted_repair_or_quality_improvement",
            "objective": "Build a missing safe capability with verified source bytes.",
            "selected": {"target_id": "browser", "target": "Browser specialist"},
        })
        workspace = self.root.parent / "workspace"
        workspace.mkdir()
        artifact = workspace / "adapter.py"
        artifact.write_text("print('candidate')\\n")
        with self.assertRaises(growth.CapabilityGrowthError):
            self.engine.bind_candidate(
                gap["gap_id"], manifest=self.manifest, artifact_path=artifact, allowed_root=workspace
            )
        outside = self.root.parent / "outside.py"
        outside.write_text("print('outside')\\n")
        manifest = dict(self.manifest, artifact_sha256=hashlib.sha256(outside.read_bytes()).hexdigest())
        with self.assertRaises(growth.CapabilityGrowthError):
            self.engine.bind_candidate(
                gap["gap_id"], manifest=manifest, artifact_path=outside, allowed_root=workspace
            )

    def test_owner_approval_reference_is_not_trusted_without_verifier(self):
        self.research()
        self.engine.record_validation("browser-workflow", attestation=self.attestation())
        untrusted = growth.CapabilityGrowthEngine(
            self.root, attestation_verifier=lambda _value: True
        )
        with self.assertRaises(growth.CapabilityGrowthError):
            untrusted.promote("browser-workflow", owner_approval_ref="owner-approval-001")

    def test_permission_list_is_not_trusted_without_permission_verifier(self):
        self.research()
        self.engine.record_validation("browser-workflow", attestation=self.attestation())
        self.engine.promote("browser-workflow", owner_approval_ref="owner-approval-001")
        untrusted = growth.CapabilityGrowthEngine(
            self.root, attestation_verifier=lambda _value: True,
            approval_verifier=lambda _ref, _record: True,
        )
        with self.assertRaises(growth.CapabilityGrowthError):
            untrusted.resolve("browser-workflow", granted_scopes=["browser:read"])

    def test_rollback_removes_capability_from_resolution(self):
        self.research()
        self.engine.record_validation("browser-workflow", attestation=self.attestation())
        self.engine.promote("browser-workflow", owner_approval_ref="owner-approval-001")
        rolled_back = self.engine.rollback("browser-workflow", reason="Integration regression detected in release qualification.")
        self.assertEqual("rolled_back", rolled_back["status"])
        with self.assertRaises(growth.CapabilityGrowthError):
            self.engine.resolve("browser-workflow", granted_scopes=["browser:read"])

    def test_registry_detects_record_tampering(self):
        self.research()
        path = self.root / "browser-workflow.json"
        value = json.loads(path.read_text())
        value["description"] = "tampered"
        path.write_text(json.dumps(value))
        with self.assertRaises(growth.CapabilityGrowthError):
            self.engine.list_records()


if __name__ == "__main__":
    unittest.main()
