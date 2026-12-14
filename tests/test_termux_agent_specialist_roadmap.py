import importlib.util
import unittest
from pathlib import Path

MODULE_PATH = Path(__file__).resolve().parents[1] / "scripts" / "jarvis_specialist_roadmap.py"
SPEC = importlib.util.spec_from_file_location("jarvis_specialist_roadmap", MODULE_PATH)
roadmap = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(roadmap)


class SpecialistRoadmapTests(unittest.TestCase):
    def test_plan_contains_exactly_21_unique_canonical_specialists(self):
        plan = roadmap.build_mission_plan()
        self.assertEqual(21, plan["specialist_count"])
        self.assertEqual(22, len(plan["tasks"]))
        self.assertEqual(22, len({task["id"] for task in plan["tasks"]}))
        self.assertEqual("repo_intelligence", plan["tasks"][0]["id"])
        self.assertEqual(
            {"repo_intelligence", "command", "brain", "voice", "memory", "agent", "phone",
             "communication", "research", "knowledge", "finance", "health",
             "fitness", "food", "education", "scholarships", "library",
             "productivity", "security", "developer", "tools", "improvement"},
            {task["id"] for task in plan["tasks"]},
        )

    def test_all_durable_task_titles_respect_ledger_limit(self):
        for task in roadmap.build_mission_plan()["tasks"]:
            self.assertLessEqual(len(task["title"]), 300, task["id"])

    def test_tasks_are_topologically_ordered(self):
        tasks = roadmap.build_mission_plan()["tasks"]
        completed = set()
        for task in tasks:
            self.assertTrue(set(task["depends_on"]).issubset(completed), task["id"])
            completed.add(task["id"])

    def test_every_specialist_waits_for_repository_intelligence(self):
        tasks = roadmap.build_mission_plan()["tasks"]
        self.assertEqual("repo_intelligence", tasks[0]["id"])
        for task in tasks[1:]:
            self.assertIn("repo_intelligence", task["depends_on"], task["id"])

    def test_every_task_contains_a_real_acceptance_contract(self):
        for item in roadmap.SPECIALIST_ROADMAP:
            self.assertGreaterEqual(len(item["acceptance"]), 3, item["id"])
            self.assertTrue(all(isinstance(x, str) and x.strip() for x in item["acceptance"]))

    def test_developer_studio_requires_real_website_and_app_delivery_loop(self):
        developer = next(item for item in roadmap.SPECIALIST_ROADMAP if item["id"] == "developer")
        contract = " ".join(developer["acceptance"])
        for requirement in (
            "complete website and Android/software projects",
            "isolated workspace",
            "command/build/test/lint/typecheck execution",
            "bounded repair/retest cycles",
            "restart recovery",
            "command injection",
            "owner-approved deployment handoff",
        ):
            self.assertIn(requirement, contract)

    def test_mission_goal_includes_continuous_improvement_after_21_specialists(self):
        plan = roadmap.build_mission_plan()
        self.assertIn("all 21 specialists", plan["goal"])
        self.assertIn("continue identifying", plan["goal"])
        self.assertIn("evidence", plan["completion_rule"])


if __name__ == "__main__":
    unittest.main()
