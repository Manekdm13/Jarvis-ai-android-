import importlib.util
import tempfile
import unittest
from pathlib import Path

MODULE_PATH = Path(__file__).resolve().parents[1] / "scripts" / "jarvis_life_improvement.py"
SPEC = importlib.util.spec_from_file_location("jarvis_life_improvement_test", MODULE_PATH)
life = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(life)

ROOT = Path(__file__).resolve().parents[1]
def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

evaluator = load_module("life_improvement_evaluator_test", "scripts/jarvis_self_improvement_evaluator.py")
growth = load_module("life_improvement_growth_test", "scripts/jarvis_capability_growth.py")
orchestrator = load_module("life_improvement_orchestrator_test", "scripts/jarvis_three_engine_orchestrator.py")


class LifeImprovementTests(unittest.TestCase):
    def plan(self, **overrides):
        values = {
            "goal": "Build a consistent learning routine",
            "domain": "learning",
            "actions": ["Choose a topic", "Complete a focused study session", "Review what I learned"],
            "success_metric": "completed study sessions per week",
            "baseline": 1,
            "target": 4,
            "direction": "increase",
            "review_interval_days": 7,
        }
        values.update(overrides)
        return life.build_life_mission(**values)

    def test_builds_user_led_plan_with_ordered_tasks_and_clear_approval_boundary(self):
        mission = self.plan()
        self.assertEqual("life_improvement", mission["kind"])
        self.assertEqual(3, len(mission["tasks"]))
        self.assertEqual([], mission["tasks"][0]["depends_on"])
        self.assertEqual(["action-01"], mission["tasks"][1]["depends_on"])
        self.assertTrue(mission["execution_policy"]["requires_user_confirmation_for_each_personal_action"])
        self.assertTrue(mission["execution_policy"]["no_autonomous_external_actions"])

    def test_mission_identity_is_deterministic_and_changes_with_goal(self):
        first = self.plan()
        self.assertEqual(first["mission_id"], self.plan()["mission_id"])
        self.assertNotEqual(first["mission_id"], self.plan(goal="Learn a new language")["mission_id"])

    def test_evaluates_increasing_metric_from_user_supplied_observation(self):
        result = life.evaluate_life_progress(self.plan(), 2.5)
        self.assertEqual("progressing", result["status"])
        self.assertEqual(0.5, result["progress_fraction"])
        self.assertEqual("user_supplied_observation", result["evidence_source"])
        self.assertFalse(result["causality_claimed"])

    def test_target_reached_and_regression_are_distinguished(self):
        mission = self.plan()
        self.assertEqual("target_reached", life.evaluate_life_progress(mission, 5)["status"])
        self.assertEqual("regressed", life.evaluate_life_progress(mission, 0)["status"])
        self.assertEqual("no_progress", life.evaluate_life_progress(mission, 1)["status"])

    def test_decreasing_metric_works_for_user_chosen_measure(self):
        mission = self.plan(baseline=8, target=4, direction="decrease")
        result = life.evaluate_life_progress(mission, 6)
        self.assertEqual("progressing", result["status"])
        self.assertEqual(0.5, result["progress_fraction"])

    def test_rejects_invalid_domains_directions_and_metric_ranges(self):
        cases = [
            {"domain": "unknown"},
            {"domain": []},
            {"direction": "flat"},
            {"baseline": 2, "target": 1, "direction": "increase"},
            {"baseline": 1, "target": 2, "direction": "decrease"},
            {"baseline": True},
            {"target": float("inf")},
            {"baseline": 10 ** 10000},
            {"review_interval_days": 0},
            {"actions": []},
            {"actions": ["repeat", " Repeat "]},
        ]
        for overrides in cases:
            with self.subTest(overrides=overrides):
                with self.assertRaises(life.LifeImprovementError):
                    self.plan(**overrides)

    def test_rejects_tampered_measurement_and_non_numeric_observation(self):
        mission = self.plan()
        mission["measurement"]["direction"] = "decrease"
        with self.assertRaises(life.LifeImprovementError):
            life.evaluate_life_progress(mission, 2)
        mission = self.plan()
        with self.assertRaises(life.LifeImprovementError):
            life.evaluate_life_progress(mission, True)

    def test_rejects_invalid_review_interval_in_persisted_mission(self):
        mission = self.plan()
        mission["measurement"]["review_interval_days"] = 0
        with self.assertRaises(life.LifeImprovementError):
            life.evaluate_life_progress(mission, 2)


    def test_life_mission_flows_through_all_three_engine_handoffs(self):
        mission = self.plan()
        decision = evaluator.evaluate_and_decide(mission, {})
        self.assertEqual("action-01", decision["selected"]["target_id"])
        with tempfile.TemporaryDirectory() as temp:
            engine = growth.CapabilityGrowthEngine(
                Path(temp) / "registry",
                attestation_verifier=lambda _attestation: False,
            )
            result = orchestrator.execute_evaluated_cycle(
                decision,
                engine,
                lambda: {
                    "ok": True,
                    "status": "completed",
                    "revision": "a" * 40,
                    "changed_files": ["scripts/jarvis_life_improvement.py", "tests/test_termux_agent_life_improvement.py"],
                    "validation_attempt_id": "life-plan-attempt-001",
                    "validation_receipt_sha256": "b" * 64,
                    "validation_workspace_digest": "c" * 64,
                    "validation_file_sha256": {
                        "scripts/jarvis_life_improvement.py": "1" * 64,
                        "tests/test_termux_agent_life_improvement.py": "2" * 64,
                    },
                    "evidence": "Life mission plan and progress evaluator validated.",
                },
            )
            handoffs = result["engine_handoffs"]
            self.assertEqual("action-01", handoffs["evaluation"]["target_id"])
            self.assertEqual("identified", handoffs["capability_growth"]["status"])
            self.assertTrue(handoffs["self_improvement"]["validated_execution"])
            self.assertFalse(handoffs["capability_growth"]["permissions_granted"])


if __name__ == "__main__":
    unittest.main()
