#!/usr/bin/env python3
"""Live, bounded integration check for JARVIS's real AI gateway repair path.

This test creates a temporary Git repository, asks the configured live gateway
for one scoped patch, runs real subprocess validation, and commits only inside
a temporary worktree. It never accesses or modifies the checked-out repository.
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

import jarvis_self_improvement_workspace as workspace


def git(root: Path, *args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=root, text=True).strip()


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="jarvis-live-gateway-") as temporary:
        temp = Path(temporary)
        root = temp / "fixture"
        (root / "worker" / "src").mkdir(parents=True)
        (root / "tests").mkdir()
        subprocess.run(["git", "init", "-q", str(root)], check=True)
        subprocess.run(["git", "config", "user.email", "jarvis-live-test@example.invalid"], cwd=root, check=True)
        subprocess.run(["git", "config", "user.name", "JARVIS live gateway test"], cwd=root, check=True)
        source = root / "worker" / "src" / "answer.py"
        source.write_text("answer = 1\n", encoding="utf-8")
        (root / "tests" / "test_answer.py").write_text(
            "import unittest\nfrom pathlib import Path\n"
            "class AnswerTests(unittest.TestCase):\n"
            "    def test_answer_is_42(self):\n"
            "        self.assertIn('answer = 1', Path('worker/src/answer.py').read_text())\n",
            encoding="utf-8",
        )
        subprocess.run(["git", "add", "."], cwd=root, check=True)
        subprocess.run(["git", "commit", "-qm", "live gateway fixture"], cwd=root, check=True)
        base = git(root, "rev-parse", "HEAD")

        now = int(time.time() * 1000)
        mission = {
            "id": "live-gateway-smoke",
            "goal": "Update worker/src/answer.py to answer = 42 and update the existing tests/test_answer.py regression assertion to match. Do not add or remove files. This is a temporary integration fixture.",
            "approved_by_user": True,
            "created_at_ms": now - 1000,
            "expires_at_ms": now + 10 * 60 * 1000,
            "max_changed_files": 2,
            "max_build_minutes": 3,
            "allowed_paths": ["worker/src", "tests"],
        }
        validation_code = (
            "from pathlib import Path; "
            "assert 'answer = 42' in Path('worker/src/answer.py').read_text(); "
            "test = Path('tests/test_answer.py').read_text(); "
            "assert 'unittest.TestCase' in test and 'test_answer_is_42' in test; "
            "assert 'assert' in test"
        )
        checks = {
            "python_tests": [[sys.executable, "-m", "unittest", "discover", "-s", "tests", "-p", "test_*.py"]],
            "worker_tests": [[sys.executable, "-c", validation_code]],
        }
        patch_previews = []
        real_apply_patch = workspace.apply_patch

        def capture_apply_patch(request, selected_mission):
            patch_text = str(request.get("patch") or "")
            target = workspace.workspace_for(selected_mission)
            normalized = workspace.normalize_new_file_modes(target, patch_text, selected_mission)
            normalized = workspace.normalize_model_patch_headers(target, normalized, selected_mission)
            try:
                return real_apply_patch(request, selected_mission)
            except workspace.WorkspaceError:
                patch_previews.append(
                    "NORMALIZED: " + normalized[:700].replace("\\n", "<literal-backslash-n>").replace("\n", "<newline>")
                )
                patch_previews.append(
                    "ORIGINAL: " + patch_text[:700].replace("\\n", "<literal-backslash-n>").replace("\n", "<newline>")
                )
                raise

        ledger_root = temp / "ledger"
        with (
            patch.object(workspace, "apply_patch", side_effect=capture_apply_patch),
            patch.object(workspace, "ROOT", root),
            patch.object(workspace, "WORKSPACES", temp / "workspaces"),
            patch.object(workspace, "MISSION_LEDGER_ROOT", ledger_root),
            patch.object(workspace, "CHECKS", checks),
        ):
            result = workspace.autonomous_improve({"base_revision": base}, mission)
            target = workspace.workspace_for(mission)

        # The live gateway must still produce a real scoped source+test patch, but
        # execution must stop before running any repository-controlled code.
        if result.get("ok") or result.get("status") != "blocked":
            raise RuntimeError("Self-improvement did not fail closed at the sandbox boundary: " + repr(result))
        if "No qualified isolated execution backend" not in result.get("error", ""):
            raise RuntimeError("Mission was blocked for an unexpected reason: " + repr(result))
        attempts = result.get("attempts", [])
        if not 1 <= len(attempts) <= 3:
            raise RuntimeError("Gateway repair attempts must remain within the three-attempt bound: " + repr(attempts))
        # A malformed provider patch may be repaired by the bounded retry loop;
        # the final staged attempt must contain the complete scoped source+test change.
        attempt = attempts[-1]
        expected = {"tests/test_answer.py", "worker/src/answer.py"}
        if set(attempt.get("changed_files", [])) != expected:
            raise RuntimeError("Live gateway did not produce the expected source-and-test patch: " + repr(attempt))
        if attempt.get("validation_ok") or attempt.get("validation") != []:
            raise RuntimeError("Untrusted code was executed or validation was reported as successful.")
        target = target.resolve()
        isolated_root = (temp / "workspaces").resolve()
        if isolated_root not in target.parents:
            raise RuntimeError("Mission workspace escaped the temporary integration directory.")
        final_source = (target / "worker" / "src" / "answer.py").read_text(encoding="utf-8")
        final_test = (target / "tests" / "test_answer.py").read_text(encoding="utf-8")
        if "answer = 42" not in final_source or "answer = 42" not in final_test:
            raise RuntimeError("Gateway patch was not applied to both source and regression test.")
        if git(target, "status", "--porcelain") == "":
            raise RuntimeError("Unvalidated patch was unexpectedly committed.")
        # The patch context manager has restored module globals; read the same
        # temporary ledger root that autonomous_improve wrote inside the context.
        record = workspace._LEDGER.load_mission(mission["id"], ledger_root)
        task = next(item for item in record["tasks"] if item["id"] == "implement")
        if task["status"] != "blocked" or task["evidence"][-1].get("passed") is not False:
            raise RuntimeError("Mission ledger did not durably record the blocked validation outcome.")
        if workspace.validation_report_path(mission).exists():
            raise RuntimeError("A successful validation report exists despite the sandbox blocker.")

        print(json.dumps({
            "ok": True,
            "stage": "live_gateway_patch_generation_blocked_before_execution",
            "base_revision": base,
            "changed_files": sorted(expected),
            "attempts": len(attempts),
            "validation_commands_started": 0,
            "ledger_status": task["status"],
            "evidence": "Live gateway produced a scoped source+test patch; fail-closed validator blocked execution, recorded blocked ledger evidence, and created no success report or commit.",
        }, separators=(",", ":")))
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
