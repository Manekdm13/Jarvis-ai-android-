import subprocess
import unittest
from unittest import mock

from scripts import jarvis_termux_agent as agent


class DeviceTaskCancellationTests(unittest.TestCase):
    def test_active_child_is_terminated_when_worker_reports_cancellation(self):
        child = mock.MagicMock()
        child.pid = 4321
        child.communicate.side_effect = [
            subprocess.TimeoutExpired("task-child", 5),
            ("", None),
        ]
        with mock.patch.object(agent.subprocess, "Popen", return_value=child) as popen, \
             mock.patch.object(agent, "task_cancel_status", return_value={
                 "ok": True, "status": "cancelled", "cancelled": True
             }), \
             mock.patch.object(agent.os, "killpg") as killpg:
            result = agent.run_task_cancellable(
                {"device_id": "termux-test", "gateway": "https://gateway.test"},
                "task-123", "worker_tests", {},
            )
        self.assertTrue(result["cancelled"])
        self.assertFalse(result["ok"])
        popen.assert_called_once()
        self.assertTrue(popen.call_args.kwargs["start_new_session"])
        killpg.assert_called_once_with(4321, agent.signal.SIGTERM)

    def test_missing_cancel_route_does_not_cancel_an_active_task(self):
        child = mock.MagicMock()
        child.pid = 4322
        child.returncode = 0
        child.communicate.side_effect = [
            subprocess.TimeoutExpired("task-child", 5),
            ('{"ok":true,"result":"done"}' + chr(10), None),
        ]
        missing = __import__("urllib.error", fromlist=["HTTPError"]).HTTPError(
            "https://gateway.test/v1/device/tasks/cancel-status", 404, "Not Found", {}, None
        )
        with mock.patch.object(agent.subprocess, "Popen", return_value=child), \
             mock.patch.object(agent, "task_cancel_status", side_effect=missing), \
             mock.patch.object(agent.os, "killpg") as killpg:
            result = agent.run_task_cancellable(
                {"device_id": "termux-test", "gateway": "https://gateway.test"},
                "task-124", "worker_tests", {},
            )
        self.assertTrue(result["ok"])
        killpg.assert_not_called()

    @mock.patch.object(agent, "run_task_cancellable", return_value={
        "ok": False, "cancelled": True, "reason": "user_requested"
    })
    @mock.patch.object(agent, "report")
    @mock.patch.object(agent, "http_json")
    def test_cancelled_task_never_submits_a_late_result(self, http_json, report, _run):
        agent.process_device_task(
            {"device_id": "termux-test", "gateway": "https://gateway.test",
             "device_token": "device-token-12345678901234567890"},
            {"id": "task-125", "action": "worker_tests", "claim_token": "claim-token-12345678901234567890"},
        )
        http_json.assert_not_called()
        self.assertTrue(any(call.args[1] == "task_started" for call in report.call_args_list))


if __name__ == "__main__":
    unittest.main()
