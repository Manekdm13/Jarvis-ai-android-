import importlib.util
import unittest
from pathlib import Path

MODULE_PATH = Path(__file__).resolve().parents[1] / "scripts" / "jarvis_life_improvement.py"
SPEC = importlib.util.spec_from_file_location("jarvis_life_improvement_test", MODULE_PATH)
life = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(life)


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
            {"direction": "flat"},
            {"baseline": 2, "target": 1, "direction": "increase"},
            {"baseline": 1, "target": 2, "direction": "decrease"},
            {"baseline": True},
            {"target": float("inf")},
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


if __name__ == "__main__":
    unittest.main()
