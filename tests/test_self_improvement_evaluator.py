import importlib.util
import unittest
from pathlib import Path

MODULE_PATH = Path(__file__).resolve().parents[1] / "scripts" / "jarvis_self_improvement_evaluator.py"
SPEC = importlib.util.spec_from_file_location("jarvis_self_improvement_evaluator_test", MODULE_PATH)
evaluator = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(evaluator)


class SelfImprovementEvaluatorTests(unittest.TestCase):
    def test_failed_acceptance_evidence_ranks_above_healthy_specialists(self):
        mission = {"mission_id": "mission-1", "tasks": [
            {"id": "brain", "title": "Brain orchestration", "status": "completed",
             "evidence": [{"passed": True, "checks": [{"passed": True}]}]},
            {"id": "voice", "title": "Voice assistant", "status": "completed",
             "evidence": [{"passed": False, "check": "urdu_streaming"}]},
        ]}
        result = evaluator.evaluate_and_decide(mission, {})
        self.assertEqual("voice", result["selected"]["target_id"])
        self.assertEqual(98, result["selected"]["score"])
        self.assertEqual("targeted_repair_or_quality_improvement", result["decision_type"])

    def test_missing_evidence_is_a_gap_not_assumed_success(self):
        mission = {"tasks": [
            {"id": "memory", "title": "Memory", "status": "completed", "evidence": []},
            {"id": "tools", "title": "Tools", "status": "completed",
             "evidence": [{"passed": True, "revision": "a" * 40}]},
        ]}
        result = evaluator.evaluate_and_decide(mission, {})
        self.assertEqual("memory", result["selected"]["target_id"])
        self.assertIn("no persisted acceptance evidence", result["selected"]["reasons"])

    def test_recent_no_change_target_is_deprioritized(self):
        mission = {"tasks": [
            {"id": "brain", "title": "Brain", "status": "completed", "evidence": []},
            {"id": "voice", "title": "Voice", "status": "completed", "evidence": []},
        ]}
        state = {"cycle_history": [
            {"outcome": "no_change", "target_id": "brain", "target": "Brain"}
        ]}
        result = evaluator.evaluate_and_decide(mission, state)
        self.assertEqual("voice", result["selected"]["target_id"])

    def test_healthy_ledger_selects_cross_specialist_integration(self):
        mission = {"mission_id": "mission-2", "tasks": [
            {"id": "brain", "status": "completed", "evidence": [{"passed": True}]},
            {"id": "tools", "status": "completed", "evidence": [{"passed": True}]},
        ]}
        result = evaluator.evaluate_and_decide(mission, {})
        self.assertIsNone(result["selected"])
        self.assertEqual("cross_specialist_integration", result["decision_type"])
        self.assertEqual(2, result["completed_task_count"])

    def test_evaluation_id_is_deterministic(self):
        mission = {"mission_id": "mission-3", "tasks": [
            {"id": "tools", "status": "completed", "evidence": [{"passed": True}]}
        ]}
        self.assertEqual(
            evaluator.evaluate_and_decide(mission, {})["evaluation_id"],
            evaluator.evaluate_and_decide(mission, {})["evaluation_id"],
        )


if __name__ == "__main__":
    unittest.main()
