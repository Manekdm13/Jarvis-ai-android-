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
import zipfile
from pathlib import Path
from unittest.mock import patch

import jarvis_self_improvement_workspace as workspace
import jarvis_developer_studio as developer_studio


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

        with (
            patch.object(workspace, "apply_patch", side_effect=capture_apply_patch),
            patch.object(workspace, "ROOT", root),
            patch.object(workspace, "WORKSPACES", temp / "workspaces"),
            patch.object(workspace, "MISSION_LEDGER_ROOT", temp / "ledger"),
            patch.object(workspace, "CHECKS", checks),
        ):
            result = workspace.autonomous_improve({"base_revision": base}, mission)
            target = workspace.workspace_for(mission)

        if not result.get("ok"):
            print(json.dumps({
                "ok": False,
                "stage": "live_gateway_autonomous_repair",
                "error": result.get("error", "The live mission did not complete."),
                "attempts": result.get("attempts", []),
                "patch_previews": patch_previews,
            }, separators=(",", ":")))
            return 1

        # Verify that the runner's reported commit is the actual HEAD of the
        # mission worktree under this temporary test root—not the default checkout.
        target = target.resolve()
        isolated_root = (temp / "workspaces").resolve()
        if isolated_root not in target.parents:
            raise RuntimeError("Mission workspace escaped the temporary integration directory.")
        if Path(git(target, "rev-parse", "--show-toplevel")).resolve() != target:
            raise RuntimeError("Resolved Git worktree root does not match the mission workspace.")
        actual_revision = git(target, "rev-parse", "HEAD")
        if actual_revision != result.get("revision"):
            raise RuntimeError("Runner-reported revision does not match the isolated worktree HEAD.")
        if git(target, "rev-parse", "HEAD^") != base:
            raise RuntimeError("Validated commit is not a direct child of the temporary fixture base.")
        final_source = (target / "worker" / "src" / "answer.py").read_text(encoding="utf-8")
        final_test = (target / "tests" / "test_answer.py").read_text(encoding="utf-8")
        if "42" not in final_source or "test_answer_is_42" not in final_test or git(target, "status", "--porcelain"):
            raise RuntimeError("Live gateway result did not produce the expected clean source-and-test commit.")
        if result.get("revision") == base or not result.get("attempts"):
            raise RuntimeError("Live gateway mission did not create a validated improvement commit.")
        successful_attempt = result["attempts"][-1]
        python_result = next(
            (item for item in successful_attempt.get("validation", []) if item.get("check") == "python_tests"),
            None,
        )
        if not python_result or "Ran 1 test" not in python_result.get("output", ""):
            raise RuntimeError("Live gateway did not execute the new regression test.")
        if set(result.get("changed_files", [])) != {"tests/test_answer.py", "worker/src/answer.py"}:
            raise RuntimeError(
                "Live gateway changed-file report does not match the source-and-test fixture: "
                + repr(result.get("changed_files"))
            )
        if not result["attempts"][-1].get("validation_ok"):
            raise RuntimeError("A live gateway attempt did not pass real validation.")

        # A second real-provider mission verifies the Developer Studio vertical
        # slice: project generation, source+test acceptance, local validation,
        # isolated commit, and ZIP packaging. It uses the same temporary fixture.
        developer_mission = {
            "id": "live-developer-studio",
            "goal": "Create a local static website for a small neighborhood bakery.",
            "approved_by_user": True,
            "created_at_ms": now - 1000,
            "expires_at_ms": now + 10 * 60 * 1000,
            "max_changed_files": 20,
            "max_build_minutes": 3,
            "max_network_megabytes": 64,
            "allowed_paths": ["projects"],
        }
        developer_request = {
            "mission": developer_mission,
            "project_name": "Neighborhood Bakery",
            "brief": "Create a polished, warm, accessible website for a neighborhood bakery. Include a hero, menu highlights, opening hours, location/contact section, responsive layout, and a small interactive menu or contact behavior. Use local assets only.",
            "base_revision": base,
        }
        developer_checks = {
            "python_tests": [[sys.executable, "-m", "unittest", "discover", "-s", "tests", "-p", "test_*.py"]],
            "worker_tests": [[sys.executable, "-c", "from pathlib import Path; assert Path('worker/src/answer.py').is_file()"]],
        }
        with (
            patch.object(workspace, "ROOT", root),
            patch.object(workspace, "WORKSPACES", temp / "workspaces"),
            patch.object(workspace, "MISSION_LEDGER_ROOT", temp / "ledger"),
            patch.object(workspace, "CHECKS", developer_checks),
            patch.object(developer_studio, "ARTIFACTS", temp / "artifacts"),
        ):
            validated_developer_mission = workspace.validate_mission(developer_request)
            developer_result = developer_studio.create_static_site(developer_request, validated_developer_mission)
            developer_target = workspace.workspace_for(validated_developer_mission)

        if not developer_result.get("ok"):
            raise RuntimeError(
                "Live Developer Studio project creation failed: "
                + json.dumps(developer_result, ensure_ascii=False)[:7000]
            )
        developer_target = developer_target.resolve()
        if (temp / "workspaces").resolve() not in developer_target.parents:
            raise RuntimeError("Developer Studio workspace escaped the temporary integration directory.")
        if git(developer_target, "rev-parse", "HEAD") != developer_result.get("revision"):
            raise RuntimeError("Developer Studio reported a revision different from its isolated worktree HEAD.")
        if git(developer_target, "rev-parse", "HEAD^") != base:
            raise RuntimeError("Developer Studio project commit is not based on the approved fixture revision.")
        if git(developer_target, "status", "--porcelain"):
            raise RuntimeError("Developer Studio left uncommitted files in the isolated project worktree.")
        expected_prefix = "projects/neighborhood-bakery/"
        if not developer_result.get("changed_files") or any(
            not path.startswith(expected_prefix) for path in developer_result["changed_files"]
        ):
            raise RuntimeError("Developer Studio changed files outside its project directory.")
        successful_project_attempt = developer_result["attempts"][-1]
        project_test = next(
            (item for item in successful_project_attempt.get("results", []) if item.get("check") == "project_tests"),
            None,
        )
        if not project_test or "Ran 1 test" not in project_test.get("output", ""):
            raise RuntimeError("Developer Studio did not execute its generated project regression test.")
        artifact_path = Path(developer_result["artifact_path"])
        if not artifact_path.is_file() or artifact_path.is_symlink():
            raise RuntimeError("Developer Studio did not create a safe ZIP artifact.")
        with zipfile.ZipFile(artifact_path) as archive:
            artifact_names = set(archive.namelist())
        required_artifacts = {
            "neighborhood-bakery/index.html",
            "neighborhood-bakery/styles.css",
            "neighborhood-bakery/app.js",
            "neighborhood-bakery/README.md",
            "neighborhood-bakery/tests/test_site.py",
        }
        if not required_artifacts.issubset(artifact_names):
            raise RuntimeError("Developer Studio ZIP is missing required website files: " + repr(sorted(required_artifacts - artifact_names)))

        print(json.dumps({
            "ok": True,
            "stage": "live_gateway_and_developer_studio",
            "base_revision": base,
            "validated_revision": result["revision"],
            "changed_files": result["changed_files"],
            "repair_attempts": len(result["attempts"]),
            "developer_project_revision": developer_result["revision"],
            "developer_project_files": developer_result["changed_files"],
            "developer_project_attempts": len(developer_result["attempts"]),
            "developer_project_artifact": str(artifact_path),
            "evidence": "Real gateway repaired a source+test change, then generated a static website in a second isolated worktree; global and project checks passed, and a local ZIP was packaged. No deployment or publication occurred.",
        }, separators=(",", ":")))
        return 0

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
