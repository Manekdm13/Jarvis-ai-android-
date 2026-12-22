import hashlib
import importlib.util
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
def load(name, path):
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

growth = load("jarvis_capability_growth_orchestration_test", "scripts/jarvis_capability_growth.py")
evaluator = load("jarvis_three_engine_evaluator_test", "scripts/jarvis_self_improvement_evaluator.py")
orchestrator = load("jarvis_three_engine_orchestrator_test", "scripts/jarvis_three_engine_orchestrator.py")


def _file_hashes(workspace, files):
    return {
        relative: hashlib.sha256((workspace / relative).read_bytes()).hexdigest()
        for relative in files
    }



class ThreeEngineOrchestrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.engine = growth.CapabilityGrowthEngine(
            Path(self.temp.name) / "registry",
            attestation_verifier=lambda _attestation: False,
        )
        self.decision = {
            "evaluation_id": "a" * 16,
            "decision_type": "targeted_repair_or_quality_improvement",
            "objective": "Improve the specialist's measured task completion and add regression coverage.",
            "rationale": "Highest-scoring dependency-ready evidence-backed weakness.",
            "selected": {"target_id": "voice", "target": "Voice specialist", "score": 98},
        }

    def tearDown(self):
        self.temp.cleanup()

    def test_evaluator_gap_is_persisted_before_real_executor_runs(self):
        observed = []
        def execute():
            gaps = self.engine.list_gaps()
            observed.append(len(gaps))
            return {"ok": True, "status": "completed", "revision": "b" * 40,
                    "changed_files": ["app/src/main/Foo.kt"],
                    "validation_attempt_id": "attempt-orchestrator-001",
                    "validation_receipt_sha256": "f" * 64,
                    "validation_workspace_digest": "c" * 64,
                    "validation_file_sha256": {"app/src/main/Foo.kt": "1" * 64},
                    "evidence": "Tests passed."}
        result = orchestrator.execute_evaluated_cycle(self.decision, self.engine, execute)
        self.assertEqual([1], observed)
        self.assertEqual("voice", result["engine_handoffs"]["evaluation"]["target_id"])
        self.assertEqual("identified", result["engine_handoffs"]["capability_growth"]["status"])
        self.assertEqual("completed", result["engine_handoffs"]["self_improvement"]["status"])
        self.assertTrue(result["engine_handoffs"]["self_improvement"]["validated_execution"])
        self.assertFalse(result["engine_handoffs"]["capability_growth"]["permissions_granted"])

    def test_real_evaluator_decision_flows_into_capability_growth_and_executor(self):
        mission = {"mission_id": "three-engine-e2e", "tasks": [
            {"id": "brain", "title": "Brain orchestration", "status": "completed",
             "depends_on": [], "evidence": [{"passed": True, "revision": "a" * 40}]},
            {"id": "voice", "title": "Voice specialist", "status": "failed",
             "depends_on": [], "evidence": [{"passed": False, "check": "wake_word"}]},
        ]}
        decision = evaluator.evaluate_and_decide(mission, {})
        self.assertEqual("voice", decision["selected"]["target_id"])

        observed_gap_counts = []
        def execute():
            observed_gap_counts.append(len(self.engine.list_gaps()))
            return {
                "ok": True, "status": "completed", "revision": "b" * 40,
                "changed_files": ["app/src/main/Voice.kt", "app/src/test/VoiceTest.kt"],
                "validation_attempt_id": "attempt-e2e-001",
                "validation_receipt_sha256": "f" * 64,
                "validation_workspace_digest": "c" * 64,
                "validation_file_sha256": {
                    "app/src/main/Voice.kt": "1" * 64,
                    "app/src/test/VoiceTest.kt": "2" * 64,
                },
            }

        result = orchestrator.execute_evaluated_cycle(decision, self.engine, execute)
        self.assertEqual([1], observed_gap_counts)
        self.assertEqual(decision["evaluation_id"], result["engine_handoffs"]["evaluation"]["evaluation_id"])
        self.assertEqual("voice", result["engine_handoffs"]["evaluation"]["target_id"])
        self.assertTrue(result["engine_handoffs"]["self_improvement"]["validated_execution"])
        self.assertEqual("identified", self.engine.list_gaps()[0]["status"])
        self.assertFalse(result["engine_handoffs"]["capability_growth"]["permissions_granted"])

    def test_verified_supervisor_receipt_identity_reaches_three_engine_handoff(self):
        result = orchestrator.execute_evaluated_cycle(
            self.decision, self.engine,
            lambda: {
                "ok": True, "status": "completed", "revision": "d" * 40,
                "changed_files": ["scripts/voice.py", "tests/test_voice.py"],
                "validation_attempt_id": "attempt-voice-001",
                "validation_receipt_sha256": "e" * 64,
                "validation_workspace_digest": "a" * 64,
                "validation_file_sha256": {
                    "scripts/voice.py": "1" * 64,
                    "tests/test_voice.py": "2" * 64,
                },
            },
        )
        handoff = result["engine_handoffs"]["self_improvement"]
        self.assertEqual("attempt-voice-001", handoff["validation_attempt_id"])
        self.assertEqual("e" * 64, handoff["validation_receipt_sha256"])
        self.assertTrue(handoff["validated_execution"])

    def test_missing_workspace_digest_never_counts_as_verified_execution(self):
        result = orchestrator.execute_evaluated_cycle(
            self.decision, self.engine,
            lambda: {
                "ok": True, "status": "completed", "revision": "d" * 40,
                "changed_files": ["scripts/voice.py", "tests/test_voice.py"],
                "validation_attempt_id": "attempt-voice-002",
                "validation_receipt_sha256": "e" * 64,
            },
        )
        self.assertFalse(result["ok"])
        self.assertEqual("blocked", result["status"])
        self.assertFalse(result["engine_handoffs"]["self_improvement"]["validated_execution"])

    def test_no_change_or_missing_receipt_never_counts_as_verified_execution(self):
        result = orchestrator.execute_evaluated_cycle(
            self.decision, self.engine,
            lambda: {
                "ok": True, "status": "no_change", "revision": "b" * 40,
                "changed_files": [],
                "capability_candidate": {
                    "manifest": {
                        "name": "unverified-candidate", "version": "1.0.0",
                        "description": "Must not be packaged without verified execution.",
                        "required_scopes": [],
                    },
                    "workspace": str(self.temp.name),
                    "changed_files": ["source.py", "test_source.py"],
                },
            },
        )
        handoff = result["engine_handoffs"]
        self.assertFalse(handoff["self_improvement"]["validated_execution"])
        self.assertEqual(
            "candidate_blocked_unverified_execution",
            handoff["capability_growth"]["candidate_state"],
        )
        self.assertEqual([], self.engine.list_records())

    def test_failed_execution_keeps_gap_open_and_never_claims_growth(self):
        result = orchestrator.execute_evaluated_cycle(
            self.decision, self.engine,
            lambda: {"ok": False, "status": "failed", "error": "Validation failed."},
        )
        self.assertEqual("identified", self.engine.list_gaps()[0]["status"])
        self.assertFalse(result["engine_handoffs"]["self_improvement"]["validated_execution"])
        self.assertEqual("awaiting_implementation_artifact",
                         result["engine_handoffs"]["capability_growth"]["candidate_state"])


    def test_real_candidate_bundle_is_packaged_and_bound_before_any_promotion(self):
        workspace = Path(self.temp.name) / "workspace"
        (workspace / "scripts").mkdir(parents=True)
        (workspace / "tests").mkdir()
        (workspace / "scripts" / "voice.py").write_text("def transcribe(audio): return audio\\n")
        (workspace / "tests" / "test_voice.py").write_text("def test_transcribe(): assert True\\n")
        def execute():
            return {
                "ok": True, "status": "completed", "revision": "c" * 40,
                "workspace": str(workspace),
                "changed_files": ["scripts/voice.py", "tests/test_voice.py"],
                "validation_attempt_id": "attempt-candidate-001",
                "validation_receipt_sha256": "a" * 64,
                "validation_workspace_digest": "b" * 64,
                "validation_file_sha256": _file_hashes(
                    workspace, ["scripts/voice.py", "tests/test_voice.py"]
                ),
                "capability_candidate": {
                    "manifest": {
                        "name": "voice-capability-v1", "version": "1.0.0",
                        "description": "A bounded candidate package for the voice specialist.",
                        "required_scopes": ["jarvis:internal"],
                    },
                    "workspace": str(workspace),
                    "changed_files": ["scripts/voice.py", "tests/test_voice.py"],
                },
            }
        result = orchestrator.execute_evaluated_cycle(self.decision, self.engine, execute)
        handoff = result["engine_handoffs"]["capability_growth"]
        self.assertEqual("candidate_proposed", handoff["candidate_state"])
        self.assertEqual("voice-capability-v1", handoff["capability_name"])
        self.assertEqual("proposed", self.engine.list_records()[0]["status"])
        self.assertEqual("candidate_proposed", self.engine.list_gaps()[0]["status"])
        self.assertFalse(handoff["permissions_granted"])
        self.assertIsNone(self.engine.list_records()[0]["validation"])

    def test_post_validation_file_mutation_blocks_capability_packaging(self):
        workspace = Path(self.temp.name) / "workspace-mutated-after-validation"
        (workspace / "scripts").mkdir(parents=True)
        (workspace / "tests").mkdir()
        source = workspace / "scripts" / "voice.py"
        test_file = workspace / "tests" / "test_voice.py"
        source.write_text("def transcribe(audio): return audio\n")
        test_file.write_text("def test_transcribe(): assert True\n")
        files = ["scripts/voice.py", "tests/test_voice.py"]

        def execute():
            validated_hashes = _file_hashes(workspace, files)
            # Simulate a concurrent change after the signed snapshot passed tests.
            source.write_text("def transcribe(audio): return 'tampered'\n")
            return {
                "ok": True, "status": "completed", "revision": "c" * 40,
                "workspace": str(workspace), "changed_files": files,
                "validation_attempt_id": "attempt-candidate-race",
                "validation_receipt_sha256": "a" * 64,
                "validation_workspace_digest": "b" * 64,
                "validation_file_sha256": validated_hashes,
                "capability_candidate": {
                    "manifest": {
                        "name": "voice-race-blocked", "version": "1.0.0",
                        "description": "Must not package bytes changed after the validation receipt.",
                        "required_scopes": ["jarvis:internal"],
                    },
                    "workspace": str(workspace), "changed_files": files,
                },
            }

        result = orchestrator.execute_evaluated_cycle(self.decision, self.engine, execute)
        handoff = result["engine_handoffs"]["capability_growth"]
        self.assertTrue(result["engine_handoffs"]["self_improvement"]["validated_execution"])
        self.assertEqual("candidate_packaging_blocked", handoff["candidate_state"])
        self.assertIn("differ from the independently validated workspace snapshot", handoff["candidate_error"])
        self.assertEqual([], self.engine.list_records())
        self.assertEqual("identified", self.engine.list_gaps()[0]["status"])

    def test_verified_cycle_without_per_file_hashes_is_not_marked_validated(self):
        result = orchestrator.execute_evaluated_cycle(
            self.decision, self.engine,
            lambda: {
                "ok": True, "status": "completed", "revision": "d" * 40,
                "changed_files": ["scripts/voice.py", "tests/test_voice.py"],
                "validation_attempt_id": "attempt-missing-file-hashes",
                "validation_receipt_sha256": "e" * 64,
                "validation_workspace_digest": "f" * 64,
            },
        )
        self.assertFalse(result["ok"])
        self.assertEqual("blocked", result["status"])
        self.assertFalse(result["engine_handoffs"]["self_improvement"]["validated_execution"])

    def test_candidate_file_manifest_must_match_the_validated_execution(self):
        workspace = Path(self.temp.name) / "workspace-mismatch"
        (workspace / "scripts").mkdir(parents=True)
        (workspace / "tests").mkdir()
        (workspace / "scripts" / "voice.py").write_text("def transcribe(audio): return audio\\n")
        (workspace / "tests" / "test_voice.py").write_text("def test_transcribe(): assert True\\n")

        def execute():
            return {
                "ok": True, "status": "completed", "revision": "c" * 40,
                "workspace": str(workspace),
                "changed_files": ["scripts/voice.py", "tests/test_voice.py"],
                "validation_attempt_id": "attempt-candidate-mismatch",
                "validation_receipt_sha256": "a" * 64,
                "validation_workspace_digest": "b" * 64,
                "validation_file_sha256": _file_hashes(
                    workspace, ["scripts/voice.py", "tests/test_voice.py"]
                ),
                "capability_candidate": {
                    "manifest": {
                        "name": "voice-unbound", "version": "1.0.0",
                        "description": "Candidate with a mismatched validated file manifest.",
                        "required_scopes": ["jarvis:internal"],
                    },
                    "workspace": str(workspace),
                    "changed_files": ["scripts/voice.py"],
                },
            }

        result = orchestrator.execute_evaluated_cycle(self.decision, self.engine, execute)
        handoff = result["engine_handoffs"]["capability_growth"]
        self.assertTrue(result["engine_handoffs"]["self_improvement"]["validated_execution"])
        self.assertEqual("candidate_blocked_unbound_to_validation", handoff["candidate_state"])
        self.assertEqual([], self.engine.list_records())
        self.assertEqual("identified", self.engine.list_gaps()[0]["status"])

    def test_candidate_workspace_must_match_the_validated_executor_workspace(self):
        workspace = Path(self.temp.name) / "validated-workspace"
        other_workspace = Path(self.temp.name) / "other-workspace"
        for root in (workspace, other_workspace):
            (root / "scripts").mkdir(parents=True)
            (root / "tests").mkdir()
            (root / "scripts" / "voice.py").write_text("def transcribe(audio): return audio\\n")
            (root / "tests" / "test_voice.py").write_text("def test_transcribe(): assert True\\n")

        def execute():
            return {
                "ok": True, "status": "completed", "revision": "d" * 40,
                "workspace": str(workspace),
                "changed_files": ["scripts/voice.py", "tests/test_voice.py"],
                "validation_attempt_id": "attempt-candidate-workspace",
                "validation_receipt_sha256": "e" * 64,
                "validation_workspace_digest": "f" * 64,
                "validation_file_sha256": _file_hashes(
                    workspace, ["scripts/voice.py", "tests/test_voice.py"]
                ),
                "capability_candidate": {
                    "manifest": {
                        "name": "voice-other-workspace", "version": "1.0.0",
                        "description": "Candidate from a different workspace than the validated run.",
                        "required_scopes": ["jarvis:internal"],
                    },
                    "workspace": str(other_workspace),
                    "changed_files": ["scripts/voice.py", "tests/test_voice.py"],
                },
            }

        result = orchestrator.execute_evaluated_cycle(self.decision, self.engine, execute)
        handoff = result["engine_handoffs"]["capability_growth"]
        self.assertEqual("candidate_blocked_unbound_to_validation", handoff["candidate_state"])
        self.assertEqual([], self.engine.list_records())

    def test_gap_recording_is_idempotent_for_same_evaluation_and_target(self):
        first = self.engine.identify_gap(self.decision)
        second = self.engine.identify_gap(self.decision)
        self.assertEqual(first["gap_id"], second["gap_id"])
        self.assertEqual(1, len(self.engine.list_gaps()))

    def test_tampered_gap_is_rejected(self):
        gap = self.engine.identify_gap(self.decision)
        path = Path(self.temp.name) / "registry" / "gaps" / (gap["gap_id"] + ".json")
        import json
        value = json.loads(path.read_text())
        value["status"] = "promoted"
        path.write_text(json.dumps(value))
        with self.assertRaises(growth.CapabilityGrowthError):
            self.engine.list_gaps()

    def test_executor_must_return_structured_result(self):
        with self.assertRaises(orchestrator.ThreeEngineOrchestrationError):
            orchestrator.execute_evaluated_cycle(self.decision, self.engine, lambda: None)


if __name__ == "__main__":
    unittest.main()
