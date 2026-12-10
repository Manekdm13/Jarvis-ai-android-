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
        subprocess.run(["git", "init", "-q", str(root)], check=True)
        subprocess.run(["git", "config", "user.email", "jarvis-live-test@example.invalid"], cwd=root, check=True)
        subprocess.run(["git", "config", "user.name", "JARVIS live gateway test"], cwd=root, check=True)
        source = root / "worker" / "src" / "answer.py"
        source.write_text("answer = 1\\n", encoding="utf-8")
        subprocess.run(["git", "add", "."], cwd=root, check=True)
        subprocess.run(["git", "commit", "-qm", "live gateway fixture"], cwd=root, check=True)
        base = git(root, "rev-parse", "HEAD")

        now = int(time.time() * 1000)
        mission = {
            "id": "live-gateway-smoke",
            "goal": "Update worker/src/answer.py so the exported answer is exactly 42. "
                    "Do not change any other file. This is a temporary integration fixture.",
            "approved_by_user": True,
            "created_at_ms": now - 1000,
            "expires_at_ms": now + 10 * 60 * 1000,
            "max_changed_files": 1,
            "max_build_minutes": 3,
            "allowed_paths": ["worker/src"],
        }
        validation_code = (
            "from pathlib import Path; namespace = {}; "
            "exec(Path('worker/src/answer.py').read_text(), namespace); "
            "assert namespace.get('answer') == 42, 'expected answer == 42'"
        )
        checks = {
            name: [[sys.executable, "-c", validation_code]]
            for name in ("worker_tests", "android_unit", "android_build")
        }
        with (
            patch.object(workspace, "ROOT", root),
            patch.object(workspace, "WORKSPACES", temp / "workspaces"),
            patch.object(workspace, "MISSION_LEDGER_ROOT", temp / "ledger"),
            patch.object(workspace, "CHECKS", checks),
        ):
            result = workspace.autonomous_improve({"base_revision": base}, mission)

        if not result.get("ok"):
            print(json.dumps({
                "ok": False,
                "stage": "live_gateway_autonomous_repair",
                "error": result.get("error", "The live mission did not complete."),
                "attempts": result.get("attempts", []),
            }, separators=(",", ":")))
            return 1

        target = workspace.workspace_for(mission)
        final_source = (target / "worker" / "src" / "answer.py").read_text(encoding="utf-8")
        if "42" not in final_source or git(target, "status", "--porcelain"):
            raise RuntimeError("Live gateway result did not produce the expected clean isolated commit.")
        if result.get("revision") == base or not result.get("attempts"):
            raise RuntimeError("Live gateway mission did not create a validated improvement commit.")
        if not all(item.get("validation_ok") for item in result["attempts"]):
            raise RuntimeError("A live gateway attempt did not pass real validation.")

        print(json.dumps({
            "ok": True,
            "stage": "live_gateway_autonomous_repair",
            "base_revision": base,
            "validated_revision": result["revision"],
            "changed_files": result["changed_files"],
            "attempts": len(result["attempts"]),
            "validation_commands_per_attempt": sum(len(item.get("validation", [])) for item in result["attempts"]),
            "evidence": "Real gateway response parsed as a scoped patch; real child-process checks passed; commit exists only in a temporary isolated worktree.",
        }, separators=(",", ":")))
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
