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

    def test_recent_verified_improvement_rotates_to_another_specialist(self):
        mission = {"tasks": [
            {"id": "brain", "title": "Brain", "status": "pending", "evidence": []},
            {"id": "voice", "title": "Voice", "status": "pending", "evidence": []},
        ]}
        state = {"cycle_history": [
            {"outcome": "improved", "target_id": "brain", "target": "Brain",
             "revision": "a" * 40, "changed_files": ["worker/src/brain.ts"]}
        ]}
        result = evaluator.evaluate_and_decide(mission, state)
        self.assertEqual("voice", result["selected"]["target_id"])
        self.assertEqual(1, result["recent_improvement_count"])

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

    def test_dependency_incomplete_task_is_not_selected_over_ready_prerequisite(self):
        mission = {"tasks": [
            {"id": "tools", "status": "pending", "depends_on": [], "evidence": []},
            {"id": "brain", "status": "blocked", "depends_on": ["tools"], "evidence": []},
            {"id": "voice", "status": "failed", "depends_on": ["brain"], "evidence": []},
        ]}
        result = evaluator.evaluate_and_decide(mission, {})
        self.assertEqual("tools", result["selected"]["target_id"])
        self.assertEqual(2, result["dependency_wait_count"])
        self.assertEqual(["brain", "voice"], result["dependency_waiting_task_ids"])

    def test_running_task_is_not_selected_for_competing_execution(self):
        mission = {"tasks": [
            {"id": "tools", "status": "running", "depends_on": [], "evidence": []},
        ]}
        result = evaluator.evaluate_and_decide(mission, {})
        self.assertIsNone(result["selected"])
        self.assertEqual("cross_specialist_integration", result["decision_type"])

    def test_nested_non_object_evidence_is_ignored_safely(self):
        mission = {"tasks": [
            {"id": "tools", "status": "completed", "evidence": ["legacy text", 3, {"passed": False}]},
        ]}
        result = evaluator.evaluate_and_decide(mission, {})
        self.assertEqual("tools", result["selected"]["target_id"])
        self.assertEqual(98, result["selected"]["score"])

    def test_unknown_dependency_is_not_treated_as_ready(self):
        mission = {"tasks": [
            {"id": "tools", "status": "pending", "depends_on": ["missing"], "evidence": []},
        ]}
        result = evaluator.evaluate_and_decide(mission, {})
        self.assertIsNone(result["selected"])
        self.assertEqual("dependency_unblock", result["decision_type"])

    def test_completed_dependency_without_passing_evidence_is_not_ready(self):
        cases = [
            {"status": "completed", "evidence": []},
            {"status": "completed", "evidence": [{"passed": False}]},
            {"status": "completed", "evidence": [{"passed": True}, {"passed": False}]},
            {"status": "running", "evidence": [{"passed": True}]},
        ]
        for prerequisite in cases:
            with self.subTest(prerequisite=prerequisite):
                mission = {"tasks": [
                    {"id": "tools", **prerequisite, "depends_on": []},
                    {"id": "brain", "status": "pending", "depends_on": ["tools"], "evidence": []},
                ]}
                result = evaluator.evaluate_and_decide(mission, {})
                if prerequisite["status"] == "running":
                    self.assertIsNone(result["selected"])
                    self.assertEqual("dependency_unblock", result["decision_type"])
                else:
                    self.assertEqual("tools", result["selected"]["target_id"])
                self.assertEqual(["brain"], result["dependency_waiting_task_ids"])


    def test_stale_failed_cycle_does_not_resurrect_completed_specialist(self):
        mission = {"mission_id": "mission-stale-retry", "tasks": [
            {"id": "brain", "title": "Brain", "status": "completed",
             "depends_on": [], "evidence": [{"passed": True, "revision": "b" * 40}]},
            {"id": "voice", "title": "Voice", "status": "completed",
             "depends_on": [], "evidence": [{"passed": True, "revision": "c" * 40}]},
        ]}
        state = {"cycle_history": [
            {"outcome": "failed", "target_id": "brain", "target": "Brain"},
        ]}
        result = evaluator.evaluate_and_decide(mission, state)
        self.assertIsNone(result["selected"])
        self.assertEqual("cross_specialist_integration", result["decision_type"])

    def test_failed_cycle_can_retry_only_while_target_remains_failed(self):
        mission = {"tasks": [
            {"id": "brain", "title": "Brain", "status": "failed",
             "depends_on": [], "evidence": [{"passed": False, "check": "routing"}]},
        ]}
        state = {"cycle_history": [
            {"outcome": "failed", "target_id": "brain", "target": "Brain"},
        ]}
        result = evaluator.evaluate_and_decide(mission, state)
        self.assertEqual("brain", result["selected"]["target_id"])
        self.assertEqual(100, result["selected"]["score"])
        self.assertEqual("mission_ledger", result["selected"]["source"])

    def test_nested_passing_evidence_unlocks_completed_dependency(self):
        mission = {"tasks": [
            {"id": "tools", "status": "completed", "depends_on": [],
             "evidence": [{"run": {"passed": True, "revision": "a" * 40}}]},
            {"id": "brain", "status": "pending", "depends_on": ["tools"], "evidence": []},
        ]}
        result = evaluator.evaluate_and_decide(mission, {})
        self.assertEqual("brain", result["selected"]["target_id"])
        self.assertEqual([], result["dependency_waiting_task_ids"])

    def test_pending_only_scheduler_does_not_select_failed_or_blocked_history(self):
        mission = {"mission_id": "mission-pending-only", "tasks": [
            {"id": "failed-specialist", "title": "Failed specialist", "status": "failed",
             "depends_on": [], "evidence": [{"passed": False}]},
            {"id": "blocked-specialist", "title": "Blocked specialist", "status": "blocked",
             "depends_on": [], "evidence": []},
            {"id": "ready-specialist", "title": "Ready specialist", "status": "pending",
             "depends_on": [], "evidence": []},
        ]}
        decision = evaluator.evaluate_and_decide(mission, {}, pending_only=True)
        self.assertEqual("ready-specialist", decision["selected"]["target_id"])
        self.assertEqual(1, decision["candidate_count"])

    def test_pending_only_scheduler_keeps_interrupted_pending_task_eligible(self):
        mission = {"mission_id": "mission-recovery", "tasks": [
            {"id": "interrupted", "title": "Interrupted task", "status": "pending",
             "depends_on": [], "evidence": [{"passed": True, "attempt": 1}]},
            {"id": "failed", "title": "Failed task", "status": "failed",
             "depends_on": [], "evidence": [{"passed": False}]},
        ]}
        decision = evaluator.evaluate_and_decide(mission, {}, pending_only=True)
        self.assertEqual("interrupted", decision["selected"]["target_id"])
        self.assertGreater(decision["selected"]["score"], 0)
