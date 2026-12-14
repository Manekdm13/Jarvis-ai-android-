import importlib.util
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

MODULE = Path(__file__).resolve().parents[1] / "scripts" / "jarvis_termux_agent.py"
SPEC = importlib.util.spec_from_file_location("jarvis_termux_agent_developer_bridge", MODULE)
agent = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(agent)


class DeveloperBridgeDispatchTests(unittest.TestCase):
    def test_developer_workspace_operations_are_forwarded_to_the_local_adapter(self):
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            scripts = project / "scripts"
            scripts.mkdir()
            adapter = scripts / "jarvis_self_improvement_workspace.py"
            adapter.write_text("# isolated adapter fixture\n")
            completed = subprocess.CompletedProcess(
                ["python", str(adapter)], 0, json.dumps({"ok": True, "status": "workspace_created"})
            )
            with patch.object(agent, "PROJECT", project), patch.object(agent.subprocess, "run", return_value=completed) as mocked:
                result = agent.run_task("self_improvement_workspace", {
                    "operation": "developer_create",
                    "mission": {"id": "developer-mission-01"},
                })
            self.assertTrue(result["ok"], result)
            args = mocked.call_args.args[0]
            self.assertEqual(args[1], str(adapter))
            self.assertEqual(args[2], "developer_create")
            self.assertEqual(args[3], "--request")
            self.assertEqual(json.loads(args[4])["mission"]["id"], "developer-mission-01")

    def test_unknown_developer_operation_is_rejected_before_subprocess(self):
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            scripts = project / "scripts"
            scripts.mkdir()
            (scripts / "jarvis_self_improvement_workspace.py").write_text("# adapter fixture\n")
            with patch.object(agent, "PROJECT", project), patch.object(agent.subprocess, "run") as mocked:
                result = agent.run_task("self_improvement_workspace", {
                    "operation": "developer_run_shell",
                    "mission": {"id": "developer-mission-02"},
                })
            self.assertFalse(result["ok"])
            self.assertIn("Unsupported", result["error"])
            mocked.assert_not_called()


if __name__ == "__main__":
    unittest.main()
