from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path
from unittest.mock import patch

MODULE = Path(__file__).resolve().parents[1] / "scripts" / "jarvis_self_improvement_workspace.py"
SPEC = importlib.util.spec_from_file_location("jarvis_developer_adapter_integration", MODULE)
adapter = importlib.util.module_from_spec(SPEC)
assert SPEC is not None and SPEC.loader is not None
SPEC.loader.exec_module(adapter)


class DeveloperAdapterIntegrationTests(unittest.TestCase):
    def test_each_developer_operation_reaches_the_real_workspace_module(self):
        mission = {
            "id": "developer-integration-01",
            "allowed_paths": ["developer_workspace"],
            "max_changed_files": 2,
        }
        operations = {
            "developer_create": {"mission_id": mission["id"]},
            "developer_inspect": {"mission_id": mission["id"]},
            "developer_write": {"mission_id": mission["id"], "files": {"index.html": "<main/>"}},
            "developer_validate": {"mission_id": mission["id"], "checks": ["node_test"]},
        }
        for operation, expected_payload in operations.items():
            with self.subTest(operation=operation):
                request = {"operation": operation, **{
                    key: value for key, value in expected_payload.items() if key != "mission_id"
                }}
                with patch.object(adapter.developer_workspace, "execute",
                                  return_value={"ok": True, "operation": operation}) as execute:
                    result = adapter.execute_developer_operation(request, mission)
                self.assertTrue(result["ok"])
                execute.assert_called_once_with(operation, expected_payload)

    def test_developer_operation_requires_explicit_scope(self):
        mission = {"id": "developer-integration-02", "allowed_paths": ["worker/src"]}
        with self.assertRaisesRegex(adapter.WorkspaceError, "developer_workspace scope"):
            adapter.execute_developer_operation({"operation": "developer_create"}, mission)

    def test_write_operation_enforces_approved_file_budget_before_workspace_write(self):
        mission = {
            "id": "developer-integration-03",
            "allowed_paths": ["developer_workspace"],
            "max_changed_files": 1,
        }
        request = {
            "operation": "developer_write",
            "files": {"index.html": "<main/>", "styles.css": "main {}"},
        }
        with patch.object(adapter.developer_workspace, "execute") as execute:
            with self.assertRaisesRegex(adapter.WorkspaceError, "file-change budget"):
                adapter.execute_developer_operation(request, mission)
        execute.assert_not_called()


if __name__ == "__main__":
    unittest.main()
