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
orchestrator = load("jarvis_three_engine_orchestrator_test", "scripts/jarvis_three_engine_orchestrator.py")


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
                    "changed_files": ["app/src/main/Foo.kt"], "evidence": "Tests passed."}
        result = orchestrator.execute_evaluated_cycle(self.decision, self.engine, execute)
        self.assertEqual([1], observed)
        self.assertEqual("voice", result["engine_handoffs"]["evaluation"]["target_id"])
        self.assertEqual("identified", result["engine_handoffs"]["capability_growth"]["status"])
        self.assertEqual("completed", result["engine_handoffs"]["self_improvement"]["status"])
        self.assertTrue(result["engine_handoffs"]["self_improvement"]["validated_execution"])
        self.assertFalse(result["engine_handoffs"]["capability_growth"]["permissions_granted"])
        self.assertEqual(1, result["engine_handoffs"]["capability_growth"]["execution_evidence_count"])
        self.assertTrue(result["engine_handoffs"]["capability_growth"]["execution_evidence_record_id"])
        self.assertEqual(1, len(self.engine.list_gaps()[0]["execution_history"]))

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

    def test_execution_evidence_is_durable_and_idempotent_across_engine_restart(self):
        gap = self.engine.identify_gap(self.decision)
        execution = {
            "ok": True,
            "status": "completed",
            "revision": "d" * 40,
            "changed_files": ["scripts/voice.py", "tests/test_voice.py"],
            "evidence": "Independent validation passed.",
        }
        first = self.engine.record_execution_outcome(
            gap["gap_id"], evaluation_id=self.decision["evaluation_id"],
            execution=execution, candidate_state="awaiting_implementation_artifact",
        )
        recovered_engine = growth.CapabilityGrowthEngine(
            Path(self.temp.name) / "registry",
            attestation_verifier=lambda _attestation: False,
        )
        recovered = recovered_engine.list_gaps()[0]
        self.assertEqual(1, len(recovered["execution_history"]))
        self.assertEqual("completed", recovered["execution_history"][0]["status"])
        self.assertTrue(recovered["execution_history"][0]["validated_execution"])
        self.assertEqual("d" * 40, recovered["execution_history"][0]["revision"])
        duplicate = recovered_engine.record_execution_outcome(
            gap["gap_id"], evaluation_id=self.decision["evaluation_id"],
            execution=execution, candidate_state="awaiting_implementation_artifact",
        )
        self.assertEqual(1, len(duplicate["execution_history"]))
        self.assertEqual(
            first["execution_history"][0]["event_id"],
            duplicate["execution_history"][0]["event_id"],
        )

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
