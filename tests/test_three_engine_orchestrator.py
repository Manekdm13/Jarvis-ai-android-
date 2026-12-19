import importlib.util
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
def load(name, path):
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

growth = load("jarvis_capability_growth_orchestration_test", "scripts/jarvis_capability_growth.py")
orchestrator = load("jarvis_three_engine_orchestrator_test", "scripts/jarvis_three_engine_orchestrator.py")
workspace_runner = load(
    "jarvis_three_engine_workspace_runner_test",
    "scripts/jarvis_self_improvement_workspace.py",
)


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
                    "evidence": "Tests passed."}
        result = orchestrator.execute_evaluated_cycle(self.decision, self.engine, execute)
        self.assertEqual([1], observed)
        self.assertEqual("voice", result["engine_handoffs"]["evaluation"]["target_id"])
        self.assertEqual("identified", result["engine_handoffs"]["capability_growth"]["status"])
        self.assertEqual("completed", result["engine_handoffs"]["self_improvement"]["status"])
        self.assertTrue(result["engine_handoffs"]["self_improvement"]["validated_execution"])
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
                "changed_files": ["scripts/voice.py", "tests/test_voice.py"],
                "validation_attempt_id": "attempt-candidate-001",
                "validation_receipt_sha256": "a" * 64,
                "validation_workspace_digest": "b" * 64,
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

    def test_initial_specialist_task_runs_through_all_three_engines(self):
        events = []
        record = {
            "mission_id": "mission-three-engines",
            "approved_by_user": True,
            "authorization_revoked": False,
            "revision": 7,
            "tasks": [{
                "id": "voice",
                "title": "Voice specialist",
                "status": "pending",
                "depends_on": [],
            }],
        }
        decision = {
            "evaluation_id": "e" * 16,
            "decision_type": "targeted_repair_or_quality_improvement",
            "objective": "Improve the voice specialist and add a focused regression test.",
            "rationale": "The evaluator selected the highest-priority ready task.",
            "selected": {"target_id": "voice", "target": "Voice specialist", "score": 98},
        }

        class FakeLedger:
            @staticmethod
            def load_mission(_mission_id, _root):
                return record

        class FakeEvaluator:
            @staticmethod
            def evaluate_and_decide(_mission, _state, *, pending_only=False):
                self.assertTrue(pending_only)
                return decision

        class FakeCapabilityEngine:
            @staticmethod
            def identify_gap(value):
                events.append("capability_gap")
                self.assertEqual(decision["evaluation_id"], value["evaluation_id"])
                return {"gap_id": "a" * 24, "target_id": "voice", "status": "identified"}

            @staticmethod
            def package_candidate(gap_id, **kwargs):
                events.append("candidate_package")
                self.assertEqual("a" * 24, gap_id)
                self.assertEqual(["scripts/voice.py", "tests/test_voice.py"], kwargs["changed_files"])
                return {"capability": {"name": "voice-capability", "artifact_sha256": "b" * 64}}

        def execute(request, mission):
            events.append("self_improvement_execute")
            self.assertEqual("voice", request["task_id"])
            self.assertEqual("mission-three-engines", mission["id"])
            return {
                "ok": True,
                "status": "completed",
                "task_id": "voice",
                "revision": "c" * 40,
                "changed_files": ["scripts/voice.py", "tests/test_voice.py"],
                "validation_attempt_id": "attempt-three-engines-001",
                "validation_receipt_sha256": "d" * 64,
                "validation_workspace_digest": "e" * 64,
                "next_task": None,
                "evidence": "Isolated specialist code and regression test passed the qualified guest checks.",
            }

        mission = {"id": "mission-three-engines"}
        saved_states = []
        with tempfile.TemporaryDirectory() as temp:
            workspace_path = Path(temp)
            with (
                patch.object(workspace_runner, "_LEDGER", FakeLedger()),
                patch.object(workspace_runner, "_EVALUATOR", FakeEvaluator()),
                patch.object(workspace_runner, "_build_capability_growth_engine",
                             return_value=(FakeCapabilityEngine(), "test-only-unavailable-provider")),
                patch.object(workspace_runner, "_load_continuous_state", return_value={}),
                patch.object(workspace_runner, "_save_continuous_state",
                             side_effect=lambda _mission_id, value: saved_states.append(value)),
                patch.object(workspace_runner, "execute_next_task", side_effect=execute),
                patch.object(workspace_runner, "workspace_for", return_value=workspace_path),
            ):
                result = workspace_runner._execute_three_engine_specialist_step(
                    mission, "f" * 40
                )

        self.assertLess(events.index("capability_gap"), events.index("self_improvement_execute"))
        self.assertEqual("validated_improvement", saved_states[0]["specialist_engine_handoffs"][0]["outcome"])
        self.assertEqual("voice", result["engine_handoffs"]["evaluation"]["target_id"])
        self.assertTrue(result["engine_handoffs"]["self_improvement"]["validated_execution"])
        self.assertEqual("candidate_proposed", result["engine_handoffs"]["capability_growth"]["candidate_state"])
        self.assertFalse(result["engine_handoffs"]["capability_growth"]["permissions_granted"])
        self.assertIn("test-only-unavailable-provider", result["capability_trust_provider_status"])

    def test_executor_must_return_structured_result(self):
        with self.assertRaises(orchestrator.ThreeEngineOrchestrationError):
            orchestrator.execute_evaluated_cycle(self.decision, self.engine, lambda: None)


if __name__ == "__main__":
    unittest.main()
