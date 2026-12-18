#!/usr/bin/env python3
"""Read-only prerequisite probe for a dedicated JARVIS Firecracker host.

This tool never creates VMs, changes host configuration, installs packages, or
executes mission payloads. A passing result means only that prerequisites appear
present; it is not proof of isolation or authorization to run generated code.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import stat
import subprocess
from pathlib import Path
from typing import Callable, Any


REQUIRED_CGROUP_CONTROLLERS = {"cpu", "memory", "pids", "io"}
REQUIRED_BINARIES = ("firecracker", "jailer", "ip", "nft")
MIN_FREE_DISK_BYTES = 10 * 1024**3
MIN_MEMORY_BYTES = 4 * 1024**3


def _read_text(path: str) -> str:
    return Path(path).read_text(encoding="utf-8").strip()


def _binary(name: str) -> str | None:
    return shutil.which(name)


def _is_char_device(path: str) -> bool:
    try:
        return stat.S_ISCHR(Path(path).stat().st_mode)
    except OSError:
        return False


def _cgroup_controllers(path: str = "/sys/fs/cgroup/cgroup.controllers") -> set[str]:
    try:
        return set(_read_text(path).split())
    except OSError:
        return set()


def _memory_bytes(path: str = "/proc/meminfo") -> int:
    try:
        for line in _read_text(path).splitlines():
            if line.startswith("MemTotal:"):
                return int(line.split()[1]) * 1024
    except (OSError, ValueError, IndexError):
        pass
    return 0


def _disk_free_bytes(path: str = "/var/lib/jarvis-firecracker") -> int:
    # Require the dedicated staging path to exist as its own mounted filesystem.
    # Never fall back to the root filesystem or create the path during preflight.
    try:
        candidate = Path(path)
        if not candidate.is_dir() or not os.path.ismount(candidate):
            return 0
        return shutil.disk_usage(candidate).free
    except OSError:
        return 0


def _run_version(binary: str) -> tuple[bool, str]:
    try:
        result = subprocess.run(
            [binary, "--version"], stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, timeout=3, check=False,
            env={"PATH": os.environ.get("PATH", "/usr/sbin:/usr/bin:/sbin:/bin"),
                 "LANG": "C", "LC_ALL": "C"},
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, type(exc).__name__
    output = (result.stdout or "").strip()[:240]
    return result.returncode == 0, output


def inspect_host(probes: dict[str, Callable[..., Any]] | None = None) -> dict[str, Any]:
    """Inspect fixed host prerequisites; probes are injectable for unit tests."""
    p = probes or {}
    machine = p.get("machine", platform.machine)()
    system = p.get("system", platform.system)()
    effective_uid = p.get("euid", getattr(os, "geteuid", lambda: -1))()
    cgroups = p.get("cgroups", _cgroup_controllers)()
    cgroup_kill = p.get(
        "cgroup_kill",
        lambda: Path("/sys/fs/cgroup/jarvis.slice/cgroup.kill").exists(),
    )()
    kvm = p.get("kvm", _is_char_device)("/dev/kvm")
    memory = p.get("memory", _memory_bytes)()
    disk = p.get("disk", _disk_free_bytes)()
    find_binary = p.get("which", _binary)
    version_probe = p.get("version", _run_version)

    checks: list[dict[str, Any]] = []

    def add(name: str, ok: bool, detail: str) -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": str(detail)[:300]})

    add("linux_host", system == "Linux", system)
    add("supported_architecture", machine in {"x86_64", "aarch64"}, machine)
    add("privileged_host_service", effective_uid == 0, "host supervisor must run as a dedicated root-owned service")
    missing_controllers = sorted(REQUIRED_CGROUP_CONTROLLERS - set(cgroups))
    add("cgroup_v2_controllers", not missing_controllers,
        "available=" + ",".join(sorted(cgroups)) + "; missing=" + ",".join(missing_controllers))
    add("cgroup_recursive_kill", cgroup_kill,
        "/sys/fs/cgroup/jarvis.slice/cgroup.kill must exist (Linux 5.14+) for bounded process-tree teardown")
    add("kvm_device", kvm, "/dev/kvm must be a character device")
    add("memory_floor", memory >= MIN_MEMORY_BYTES, str(memory))
    add("dedicated_disk_floor", disk >= MIN_FREE_DISK_BYTES, str(disk))

    versions: dict[str, str] = {}
    for name in REQUIRED_BINARIES:
        path = find_binary(name)
        ok = bool(path)
        detail = path or "not found on PATH"
        if ok and name in {"firecracker", "jailer"}:
            version_ok, version = version_probe(path)
            ok = version_ok
            versions[name] = version
            detail = path + ": " + version
        add("binary_" + name, ok, detail)

    failed = [item["name"] for item in checks if not item["ok"]]
    return {
        "schema_version": 1,
        "status": "candidate_host_ready_for_security_qualification" if not failed else "host_prerequisites_missing",
        "ready_for_execution": False,
        "execution_enabled": False,
        "checks": checks,
        "failed_checks": failed,
        "versions": versions,
        "limitations": [
            "This read-only preflight does not prove VM isolation, default-deny egress, resource enforcement, secret absence, fencing, staging safety, or teardown.",
            "A passing preflight is not authorization to execute generated code.",
            "Independent adversarial qualification and a separately approved host deployment are still required."
        ],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="emit machine-readable JSON")
    args = parser.parse_args()
    result = inspect_host()
    if args.json:
        print(json.dumps(result, sort_keys=True))
    else:
        print("JARVIS Firecracker host preflight: " + result["status"])
        for item in result["checks"]:
            print(("[PASS] " if item["ok"] else "[FAIL] ") + item["name"] + ": " + item["detail"])
        print("Execution enabled: no")
        print("A passing preflight is not a sandbox security qualification.")
    return 0 if not result["failed_checks"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
