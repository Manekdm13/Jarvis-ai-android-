import importlib.util
import tempfile
import unittest
from pathlib import Path

MODULE_PATH = Path(__file__).resolve().parents[1] / "scripts" / "jarvis_engineering_mission_ledger.py"
SPEC = importlib.util.spec_from_file_location("jarvis_engineering_mission_ledger", MODULE_PATH)
ledger = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(ledger)

from types import SimpleNamespace
LedgerError = ledger.LedgerError
create_mission = ledger.create_mission
load_mission = ledger.load_mission
next_ready_task = ledger.next_ready_task
transition_task = ledger.transition_task

# from jarvis_engineering_mission_ledger import (


class EngineeringMissionLedgerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.tasks = [
            {"id": "map", "title": "Map repository architecture"},
            {"id": "plan", "title": "Decompose engineering goals", "depends_on": ["map"]},
            {"id": "implement", "title": "Implement the first scoped task", "depends_on": ["plan"]},
        ]

    def tearDown(self):
        self.temp.cleanup()

    def create(self):
        return create_mission("mission-1", "Build a reliable autonomous engineering core",
                              self.tasks, approved_by_user=True, root=self.root)

    def test_mission_is_persisted_and_resumes_from_disk(self):
        created = self.create()
        loaded = load_mission("mission-1", self.root)
        self.assertEqual(created, loaded)
        self.assertEqual("map", next_ready_task(loaded)["id"])
        self.assertEqual(0o600, (self.root / "mission-1.json").stat().st_mode & 0o777)

    def test_dependency_blocks_later_task_until_prerequisite_completes(self):
        mission = self.create()
        with self.assertRaises(LedgerError):
            transition_task("mission-1", "plan", "running",
                            expected_revision=mission["revision"], root=self.root)
        mission = transition_task("mission-1", "map", "running",
                                   expected_revision=mission["revision"], root=self.root)
        mission = transition_task("mission-1", "map", "completed",
                                   expected_revision=mission["revision"],
                                   checkpoint={"commit": "abc123"},
                                   evidence={"checks": ["architecture_scan"], "passed": True},
                                   root=self.root)
        self.assertEqual("plan", next_ready_task(mission)["id"])

    def test_running_task_records_attempt_and_checkpoint(self):
        mission = self.create()
        mission = transition_task("mission-1", "map", "running",
                                   expected_revision=mission["revision"], root=self.root)
        self.assertEqual(1, mission["tasks"][0]["attempts"])
        self.assertEqual("running", load_mission("mission-1", self.root)["tasks"][0]["status"])

    def test_revision_conflict_prevents_lost_updates(self):
        mission = self.create()
        transition_task("mission-1", "map", "running",
                        expected_revision=mission["revision"], root=self.root)
        with self.assertRaises(LedgerError):
            transition_task("mission-1", "map", "completed",
                            expected_revision=mission["revision"], root=self.root)

    def test_invalid_dependency_graph_is_rejected(self):
        cyclic = [
            {"id": "a", "title": "A", "depends_on": ["b"]},
            {"id": "b", "title": "B", "depends_on": ["a"]},
        ]
        with self.assertRaises(LedgerError):
            create_mission("cycle", "Reject cycles", cyclic,
                           approved_by_user=True, root=self.root)

    def test_mission_requires_approval_and_does_not_overwrite_history(self):
        with self.assertRaises(LedgerError):
            create_mission("mission-1", "No approval", self.tasks,
                           approved_by_user=False, root=self.root)
        self.create()
        with self.assertRaises(LedgerError):
            self.create()


if __name__ == "__main__":
    unittest.main()
