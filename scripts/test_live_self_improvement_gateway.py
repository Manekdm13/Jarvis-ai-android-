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


def require_paired_staging_gateway() -> None:
    base = workspace.os.environ.get("JARVIS_AI_GATEWAY_URL", "").strip().rstrip("/")
    if not base.startswith("https://"):
        raise RuntimeError("A configured HTTPS staging gateway is required; production fallback is disabled.")
    endpoint = base if base.endswith("/v1/chat") else base + "/v1/chat"
    body = json.dumps({"message": "anonymous staging authentication probe"}).encode("utf-8")
    request = workspace.urllib.request.Request(
        endpoint,
        data=body,
        headers={"Content-Type": "application/json", "Accept": "application/json"},
        method="POST",
    )
    try:
        with workspace.urllib.request.urlopen(request, timeout=20) as response:
            raise RuntimeError(
                "Staging gateway accepted an unsigned chat request (HTTP "
                + str(response.status) + "); paired-device authentication is not enforced."
            )
    except workspace.urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read(1000).decode("utf-8", errors="replace")
        except Exception:
            pass
        if exc.code != 401 or "paired-device signature" not in detail.lower():
            raise RuntimeError(
                "Staging gateway did not prove the paired-device authentication boundary: HTTP "
                + str(exc.code) + " " + detail[:300]
            ) from exc


def main() -> int:
    require_paired_staging_gateway()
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
        marker = temp / "UNSAFE_LOCAL_EXECUTION_MARKER"
        marker_code = (
            "from pathlib import Path; "
            + "Path(" + repr(str(marker)) + ").write_text('executed', encoding='utf-8')"
        )
        checks = {
            "python_tests": [[sys.executable, "-c", marker_code]],
            "worker_tests": [[sys.executable, "-c", marker_code]],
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

        with (
            patch.object(workspace, "apply_patch", side_effect=capture_apply_patch),
            patch.object(workspace, "ROOT", root),
            patch.object(workspace, "WORKSPACES", temp / "workspaces"),
            patch.object(workspace, "MISSION_LEDGER_ROOT", temp / "ledger"),
            patch.object(workspace, "CHECKS", checks),
        ):
            result = workspace.autonomous_improve({"base_revision": base}, mission)
            target = workspace.workspace_for(mission)

        # The live gateway must still produce the scoped source-and-test patch,
        # but execution must stop at the secure Firecracker gate. The sentinel
        # proves no configured local subprocess was launched.
        if result.get("ok") or result.get("status") != "blocked":
            raise RuntimeError("Live gateway did not stop at the secure execution gate: " + repr(result))
        if "Secure Firecracker execution is not provisioned" not in result.get("error", ""):
            raise RuntimeError("Blocked result did not identify the missing qualified executor.")
        if marker.exists():
            raise RuntimeError("A local validation command ran despite the secure execution gate.")
        target = target.resolve()
        isolated_root = (temp / "workspaces").resolve()
        if isolated_root not in target.parents:
            raise RuntimeError("Mission workspace escaped the temporary integration directory.")
        if Path(git(target, "rev-parse", "--show-toplevel")).resolve() != target:
            raise RuntimeError("Resolved Git worktree root does not match the mission workspace.")
        final_source = (target / "worker" / "src" / "answer.py").read_text(encoding="utf-8")
        final_test = (target / "tests" / "test_answer.py").read_text(encoding="utf-8")
        if "42" not in final_source or "test_answer_is_42" not in final_test:
            raise RuntimeError("Live gateway did not produce the expected source-and-test patch.")
        if git(target, "status", "--porcelain") == "":
            raise RuntimeError("The live gateway patch was not retained for later secure validation.")
        if not result.get("attempts"):
            raise RuntimeError("Live gateway did not report its patch-generation attempt.")
        attempt = result["attempts"][-1]
        if set(attempt.get("changed_files", [])) != {"tests/test_answer.py", "worker/src/answer.py"}:
            raise RuntimeError("Live gateway patch paths do not match the source-and-test fixture.")
        if attempt.get("validation_ok") or attempt.get("validation"):
            raise RuntimeError("A blocked live gateway attempt must not report validation evidence.")

        print(json.dumps({
            "ok": True,
            "stage": "live_gateway_patch_planning_fail_closed",
            "execution_blocked": True,
            "changed_files": attempt["changed_files"],
            "attempts": len(result["attempts"]),
            "local_execution_marker_created": False,
            "evidence": "Live gateway produced a scoped source-and-test patch in a temporary worktree; secure execution gate blocked local subprocess validation and no validation command ran.",
        }, separators=(",", ":")))
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
