#!/usr/bin/env python3
"""Restore the exact CI-generated npm lockfile from its hash-pinned gzip archive."""
from __future__ import annotations

import gzip
import hashlib
import json
import os
import tempfile
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
WORKER = ROOT / "worker"
ARCHIVE = WORKER / "package-lock.json.gz"
OUTPUT = WORKER / "package-lock.json"
EXPECTED_ARCHIVE_SHA256 = "58b895d72466f2df4861aa4d4376d37f3fb66561918865aae6db53b50c46068a"
EXPECTED_LOCK_SHA256 = "4d7088dd9289424f98113e4d4e4144e65d399da9fa2ed770a35436590c28eada"

def fail(message: str) -> None:
    raise SystemExit(f"Worker lockfile restore refused: {message}")

def main() -> None:
    try:
        archive = ARCHIVE.read_bytes()
    except OSError as exc:
        fail(f"cannot read pinned archive: {exc}")

    if hashlib.sha256(archive).hexdigest() != EXPECTED_ARCHIVE_SHA256:
        fail("compressed lockfile SHA-256 does not match the reviewed CI artifact")

    try:
        lock_bytes = gzip.decompress(archive)
    except (OSError, EOFError) as exc:
        fail(f"compressed lockfile is invalid: {exc}")

    if hashlib.sha256(lock_bytes).hexdigest() != EXPECTED_LOCK_SHA256:
        fail("decompressed lockfile SHA-256 does not match the reviewed CI artifact")

    try:
        package = json.loads((WORKER / "package.json").read_text(encoding="utf-8"))
        lock = json.loads(lock_bytes)
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        fail(f"package metadata is invalid: {exc}")

    if lock.get("lockfileVersion") != 3 or lock.get("name") != package.get("name"):
        fail("lockfile version or package identity does not match package.json")

    root = lock.get("packages", {}).get("")
    if not isinstance(root, dict):
        fail("lockfile root package metadata is missing")

    for field in ("dependencies", "devDependencies", "optionalDependencies"):
        expected = package.get(field, {})
        actual = root.get(field, {})
        if actual != expected:
            fail(f"root {field} do not exactly match package.json")

    packages = lock.get("packages")
    if not isinstance(packages, dict) or len(packages) < 2:
        fail("lockfile package graph is empty")

    for package_path, metadata in packages.items():
        if not isinstance(metadata, dict):
            fail(f"invalid package entry: {package_path!r}")
        resolved = metadata.get("resolved")
        if resolved:
            parsed = urlparse(resolved)
            if parsed.scheme != "https" or parsed.hostname != "registry.npmjs.org" or parsed.username or parsed.password:
                fail(f"non-registry or insecure package source in {package_path!r}")

    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=".package-lock.", suffix=".tmp", dir=OUTPUT.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(lock_bytes)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temp_name, 0o600)
        os.replace(temp_name, OUTPUT)
    finally:
        try:
            os.unlink(temp_name)
        except FileNotFoundError:
            pass

    print(
        f"Restored {OUTPUT.relative_to(ROOT)}: "
        f"{len(packages) - 1} locked packages, lockfileVersion=3, "
        f"sha256={EXPECTED_LOCK_SHA256}"
    )

if __name__ == "__main__":
    main()
