#!/usr/bin/env python3
"""Durable, fail-closed capability growth lifecycle for JARVIS.

This engine manages proposals and verified capability metadata. It never
executes generated code, grants permissions, installs apps, or performs external
side effects. Promotion requires a trusted sandbox attestation verifier.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import time
from pathlib import Path
from typing import Any, Callable

_NAME = re.compile(r"^[a-z][a-z0-9-]{1,47}$")
_VERSION = re.compile(r"^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$")
_SCOPE = re.compile(r"^[a-z][a-z0-9:_-]{1,63}$")
_MAX_RECORD_BYTES = 64 * 1024


class CapabilityGrowthError(RuntimeError):
    """A capability lifecycle transition was unsafe or invalid."""


def _canonical(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _digest(value: Any) -> str:
    return hashlib.sha256(_canonical(value)).hexdigest()


def _safe_store(root: Path) -> Path:
    root = root.expanduser()
    if root.exists() and (root.is_symlink() or not root.is_dir()):
        raise CapabilityGrowthError("Capability registry root must be a real directory.")
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        root.chmod(0o700)
    except OSError:
        pass
    return root


class CapabilityGrowthEngine:
    """Persistent propose -> research -> sandbox-validate -> promote -> rollback flow."""

    def __init__(self, root: Path, *, attestation_verifier: Callable[[dict], bool]):
        if not callable(attestation_verifier):
            raise CapabilityGrowthError("A trusted sandbox attestation verifier is required.")
        self.root = _safe_store(Path(root))
        self._verify_attestation = attestation_verifier

    def _path(self, name: str) -> Path:
        if not isinstance(name, str) or not _NAME.fullmatch(name):
            raise CapabilityGrowthError("Capability name is invalid.")
        return self.root / (name + ".json")

    def _read(self, name: str) -> dict:
        path = self._path(name)
        if path.is_symlink() or not path.is_file():
            raise CapabilityGrowthError("Capability record does not exist as a regular file.")
        raw = path.read_bytes()
        if len(raw) > _MAX_RECORD_BYTES:
            raise CapabilityGrowthError("Capability record exceeds its storage budget.")
        try:
            record = json.loads(raw.decode("utf-8"))
        except (UnicodeError, json.JSONDecodeError) as exc:
            raise CapabilityGrowthError("Capability record is corrupt.") from exc
        if not isinstance(record, dict) or record.get("integrity") != _digest({k: v for k, v in record.items() if k != "integrity"}):
            raise CapabilityGrowthError("Capability record integrity check failed.")
        return record

    def _write(self, record: dict) -> dict:
        payload = {k: v for k, v in record.items() if k != "integrity"}
        payload["updated_at_ms"] = int(time.time() * 1000)
        payload["integrity"] = _digest(payload)
        encoded = _canonical(payload) + b"\n"
        if len(encoded) > _MAX_RECORD_BYTES:
            raise CapabilityGrowthError("Capability record exceeds its storage budget.")
        path = self._path(payload["name"])
        fd, temporary = tempfile.mkstemp(prefix=".capability-", dir=self.root)
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "wb") as stream:
                stream.write(encoded)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
        finally:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass
        return payload

    def propose(self, manifest: dict) -> dict:
        if not isinstance(manifest, dict):
            raise CapabilityGrowthError("A capability manifest is required.")
        required = {"name", "version", "description", "artifact_sha256", "required_scopes"}
        if set(manifest) != required:
            raise CapabilityGrowthError("Capability manifest fields are not canonical.")
        name, version = manifest["name"], manifest["version"]
        description, artifact = manifest["description"], manifest["artifact_sha256"]
        scopes = manifest["required_scopes"]
        self._path(name)
        if not isinstance(version, str) or not _VERSION.fullmatch(version):
            raise CapabilityGrowthError("Capability version must use semantic MAJOR.MINOR.PATCH.")
        if not isinstance(description, str) or not 12 <= len(description.strip()) <= 500:
            raise CapabilityGrowthError("Capability description must contain 12–500 characters.")
        if not isinstance(artifact, str) or not re.fullmatch(r"[0-9a-f]{64}", artifact):
            raise CapabilityGrowthError("Capability artifact must be identified by a SHA-256 digest.")
        if (not isinstance(scopes, list) or len(scopes) > 16 or
                any(not isinstance(scope, str) or not _SCOPE.fullmatch(scope) for scope in scopes) or
                len(set(scopes)) != len(scopes)):
            raise CapabilityGrowthError("Capability permission scopes are invalid.")
        path = self._path(name)
        if path.exists():
            raise CapabilityGrowthError("Capability name already exists; create a new versioned name.")
        now = int(time.time() * 1000)
        return self._write({
            "schema_version": 1, "name": name, "version": version,
            "description": description.strip(), "artifact_sha256": artifact,
            "required_scopes": sorted(scopes), "status": "proposed",
            "research": None, "validation": None, "promotion": None,
            "created_at_ms": now, "updated_at_ms": now, "rollback_of": None,
        })

    def record_research(self, name: str, *, summary: str, sources: list[str]) -> dict:
        record = self._read(name)
        if record["status"] != "proposed":
            raise CapabilityGrowthError("Research can only be attached to a proposed capability.")
        if not isinstance(summary, str) or not 20 <= len(summary.strip()) <= 2000:
            raise CapabilityGrowthError("Research summary must contain 20–2000 characters.")
        if not isinstance(sources, list) or not 1 <= len(sources) <= 12:
            raise CapabilityGrowthError("At least one and at most twelve research sources are required.")
        clean = []
        for source in sources:
            if not isinstance(source, str) or len(source) > 2048:
                raise CapabilityGrowthError("Research source URL is invalid.")
            from urllib.parse import urlsplit
            parsed = urlsplit(source)
            if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
                raise CapabilityGrowthError("Research sources must be credential-free HTTPS URLs.")
            clean.append(source)
        if len(set(clean)) != len(clean):
            raise CapabilityGrowthError("Research source URLs must be unique.")
        record["research"] = {"summary": summary.strip(), "sources": clean, "recorded_at_ms": int(time.time() * 1000)}
        record["status"] = "researched"
        return self._write(record)

    def record_validation(self, name: str, *, attestation: dict) -> dict:
        record = self._read(name)
        if record["status"] != "researched":
            raise CapabilityGrowthError("Sandbox validation requires a researched capability.")
        if not isinstance(attestation, dict):
            raise CapabilityGrowthError("A sandbox attestation is required.")
        # The verifier is supplied by the trusted sandbox integration. A JSON
        # flag such as passed=true is not sufficient evidence on its own.
        try:
            trusted = self._verify_attestation(attestation) is True
        except Exception:
            trusted = False
        if not trusted:
            raise CapabilityGrowthError("Sandbox attestation is missing, untrusted, or failed verification.")
        if attestation.get("artifact_sha256") != record["artifact_sha256"]:
            raise CapabilityGrowthError("Sandbox attestation does not match the proposed artifact digest.")
        if attestation.get("result") != "passed":
            raise CapabilityGrowthError("Sandbox did not report a passing validation result.")
        checks = attestation.get("checks")
        if (not isinstance(checks, list) or not checks or len(checks) > 32 or
                any(not isinstance(item, str) or not item.strip() or len(item) > 120 for item in checks)):
            raise CapabilityGrowthError("Sandbox attestation must list bounded validation checks.")
        record["validation"] = {
            "attestation_id": str(attestation.get("attestation_id", ""))[:128],
            "artifact_sha256": record["artifact_sha256"],
            "checks": checks, "result": "passed",
            "validated_at_ms": int(time.time() * 1000),
        }
        record["status"] = "validated"
        return self._write(record)

    def promote(self, name: str, *, owner_approval_ref: str | None = None) -> dict:
        record = self._read(name)
        if record["status"] != "validated" or not record.get("validation"):
            raise CapabilityGrowthError("Only sandbox-validated capabilities can be promoted.")
        if not record["required_scopes"]:
            approval = "not_required_no_external_scopes"
        else:
            if not isinstance(owner_approval_ref, str) or not re.fullmatch(r"[A-Za-z0-9._:-]{8,128}", owner_approval_ref):
                raise CapabilityGrowthError("Capabilities requiring permissions need a separately verified owner approval reference.")
            approval = owner_approval_ref
        record["promotion"] = {
            "approved_scope_reference": approval,
            "promoted_at_ms": int(time.time() * 1000),
            "permissions_granted": False,
        }
        record["status"] = "promoted"
        return self._write(record)

    def resolve(self, name: str, *, granted_scopes: list[str]) -> dict:
        record = self._read(name)
        if record["status"] != "promoted":
            raise CapabilityGrowthError("Capability is not promoted and cannot be activated.")
        if not isinstance(granted_scopes, list):
            raise CapabilityGrowthError("Granted scopes must be an explicit list.")
        if not set(record["required_scopes"]).issubset(set(granted_scopes)):
            raise CapabilityGrowthError("Capability remains dormant: required permission scopes are not granted.")
        # Return metadata only. The caller's registry adapter loads the exact
        # digest-pinned artifact; this method never imports or executes it.
        return {key: record[key] for key in ("name", "version", "description", "artifact_sha256", "required_scopes", "status")}

    def rollback(self, name: str, *, reason: str) -> dict:
        record = self._read(name)
        if record["status"] != "promoted":
            raise CapabilityGrowthError("Only a promoted capability can be rolled back.")
        if not isinstance(reason, str) or not 8 <= len(reason.strip()) <= 500:
            raise CapabilityGrowthError("A concrete rollback reason is required.")
        record["status"] = "rolled_back"
        record["rollback_of"] = record["artifact_sha256"]
        record["rollback_reason"] = reason.strip()
        record["promotion"] = None
        return self._write(record)

    def list_records(self) -> list[dict]:
        records = []
        for path in sorted(self.root.glob("*.json")):
            if path.is_symlink() or not path.is_file():
                raise CapabilityGrowthError("Capability registry contains an unsafe filesystem entry.")
            records.append(self._read(path.stem))
        return records
