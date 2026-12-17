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
import stat
import zipfile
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

    def __init__(
        self,
        root: Path,
        *,
        attestation_verifier: Callable[[dict], bool],
        approval_verifier: Callable[[str, dict], bool] | None = None,
        permission_verifier: Callable[[str, list[str]], bool] | None = None,
    ):
        if not callable(attestation_verifier):
            raise CapabilityGrowthError("A trusted sandbox attestation verifier is required.")
        if approval_verifier is not None and not callable(approval_verifier):
            raise CapabilityGrowthError("Owner approval verifier must be callable.")
        if permission_verifier is not None and not callable(permission_verifier):
            raise CapabilityGrowthError("Permission grant verifier must be callable.")
        self.root = _safe_store(Path(root))
        self._verify_attestation = attestation_verifier
        # Missing external trust providers fail closed. A syntactically valid
        # reference or caller-supplied scope list is not proof of authorization.
        self._verify_approval = approval_verifier or (lambda _reference, _record: False)
        self._verify_permissions = permission_verifier or (lambda _scope, _granted: False)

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
            try:
                approved = self._verify_approval(owner_approval_ref, record) is True
            except Exception:
                approved = False
            if not approved:
                raise CapabilityGrowthError("Owner approval reference is not verified by the trusted approval provider.")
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
        if (any(not isinstance(scope, str) or not _SCOPE.fullmatch(scope) for scope in granted_scopes)
                or len(set(granted_scopes)) != len(granted_scopes)):
            raise CapabilityGrowthError("Granted permission scopes are malformed or duplicated.")
        if not set(record["required_scopes"]).issubset(set(granted_scopes)):
            raise CapabilityGrowthError("Capability remains dormant: required permission scopes are not granted.")
        for scope in record["required_scopes"]:
            try:
                trusted = self._verify_permissions(scope, granted_scopes) is True
            except Exception:
                trusted = False
            if not trusted:
                raise CapabilityGrowthError("Permission grant is not verified by the trusted permission provider.")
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


    def identify_gap(self, decision: dict) -> dict:
        """Persist an evaluator finding as a capability-growth work item.

        This records a gap only. It does not claim an artifact exists, validate
        generated code, promote a capability, or grant any permission.
        """
        if not isinstance(decision, dict):
            raise CapabilityGrowthError("An evaluator decision is required.")
        evaluation_id = decision.get("evaluation_id")
        decision_type = decision.get("decision_type")
        objective = decision.get("objective")
        selected = decision.get("selected")
        if not isinstance(evaluation_id, str) or not re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", evaluation_id):
            raise CapabilityGrowthError("Evaluator decision ID is invalid.")
        if not isinstance(decision_type, str) or not re.fullmatch(r"[a-z_]{3,64}", decision_type):
            raise CapabilityGrowthError("Evaluator decision type is invalid.")
        if not isinstance(objective, str) or not 12 <= len(objective.strip()) <= 2000:
            raise CapabilityGrowthError("Evaluator objective is invalid.")
        if selected is not None and not isinstance(selected, dict):
            raise CapabilityGrowthError("Evaluator target must be an object or null.")
        target_id = str((selected or {}).get("target_id") or decision_type)
        if not re.fullmatch(r"[A-Za-z0-9._-]{1,96}", target_id):
            raise CapabilityGrowthError("Evaluator target identifier is invalid.")
        gap_id = hashlib.sha256((evaluation_id + ":" + target_id).encode("utf-8")).hexdigest()[:24]
        gaps_root = _safe_store(self.root / "gaps")
        path = gaps_root / (gap_id + ".json")
        if path.is_symlink():
            raise CapabilityGrowthError("Capability gap record cannot be a symbolic link.")
        if path.exists():
            try:
                existing = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise CapabilityGrowthError("Capability gap record is unreadable.") from exc
            if not isinstance(existing, dict) or existing.get("integrity") != _digest(
                {key: value for key, value in existing.items() if key != "integrity"}
            ):
                raise CapabilityGrowthError("Capability gap record integrity check failed.")
            if existing.get("evaluation_id") != evaluation_id or existing.get("target_id") != target_id:
                raise CapabilityGrowthError("Capability gap ID collision detected.")
            return existing
        payload = {
            "schema_version": 1,
            "gap_id": gap_id,
            "evaluation_id": evaluation_id,
            "decision_type": decision_type,
            "target_id": target_id,
            "target": str((selected or {}).get("target") or target_id)[:300],
            "objective": objective.strip(),
            "rationale": str(decision.get("rationale") or "")[:1000],
            "status": "identified",
            "artifact_sha256": None,
            "capability_name": None,
            "created_at_ms": int(time.time() * 1000),
            "updated_at_ms": int(time.time() * 1000),
        }
        payload["integrity"] = _digest(payload)
        encoded = _canonical(payload) + b"\n"
        fd, temporary = tempfile.mkstemp(prefix=".gap-", dir=gaps_root)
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


    def record_execution_outcome(self, gap_id: str, *, evaluation_id: str, execution: dict,
                                 candidate_state: str) -> dict:
        """Persist specialist execution evidence on the evaluator's capability gap.

        The record links all three engines without treating a passing code change as
        a promoted capability. Raw evidence is reduced to a digest before storage.
        """
        if not isinstance(gap_id, str) or not re.fullmatch(r"[0-9a-f]{24}", gap_id):
            raise CapabilityGrowthError("Capability gap identifier is invalid.")
        if not isinstance(evaluation_id, str) or not re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", evaluation_id):
            raise CapabilityGrowthError("Evaluator decision ID is invalid.")
        if not isinstance(execution, dict):
            raise CapabilityGrowthError("Specialist execution result must be an object.")
        status = execution.get("status")
        if status not in ("completed", "no_change", "failed", "blocked", "unknown"):
            raise CapabilityGrowthError("Specialist execution status is invalid.")
        if not isinstance(execution.get("ok"), bool):
            raise CapabilityGrowthError("Specialist execution must explicitly report its success state.")
        revision = execution.get("revision")
        if revision is not None and (not isinstance(revision, str) or not re.fullmatch(r"[0-9a-f]{7,64}", revision)):
            raise CapabilityGrowthError("Specialist execution revision is invalid.")
        changed_files = execution.get("changed_files", [])
        if not isinstance(changed_files, list) or len(changed_files) > 128 or any(
            not isinstance(item, str) or not item or len(item) > 512 for item in changed_files
        ):
            raise CapabilityGrowthError("Specialist changed-file evidence is invalid.")
        evidence = execution.get("evidence", "")
        if not isinstance(evidence, str) or len(evidence) > 20_000:
            raise CapabilityGrowthError("Specialist execution evidence exceeds its storage budget.")
        if candidate_state not in (
            "candidate_proposed", "candidate_packaging_blocked", "awaiting_implementation_artifact"
        ):
            raise CapabilityGrowthError("Capability candidate state is invalid.")

        gaps_root = self.root / "gaps"
        path = gaps_root / (gap_id + ".json")
        if path.is_symlink() or not path.is_file():
            raise CapabilityGrowthError("Capability gap does not exist as a regular record.")
        try:
            gap = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise CapabilityGrowthError("Capability gap record is unreadable.") from exc
        if not isinstance(gap, dict) or gap.get("integrity") != _digest(
            {key: value for key, value in gap.items() if key != "integrity"}
        ):
            raise CapabilityGrowthError("Capability gap record integrity check failed.")
        if gap.get("evaluation_id") != evaluation_id:
            raise CapabilityGrowthError("Execution evidence does not match the capability gap's evaluator decision.")

        event = {
            "status": status,
            "validated_execution": execution.get("ok") is True and status in ("completed", "no_change"),
            "revision": revision,
            "changed_files_count": len(changed_files),
            "evidence_sha256": hashlib.sha256(evidence.encode("utf-8")).hexdigest(),
            "candidate_state": candidate_state,
            "recorded_at_ms": int(time.time() * 1000),
        }
        event_id = hashlib.sha256((gap_id + ":" + _canonical({
            key: value for key, value in event.items() if key != "recorded_at_ms"
        }).decode("utf-8")).encode("utf-8")).hexdigest()[:24]
        history = gap.get("execution_history", [])
        if not isinstance(history, list):
            raise CapabilityGrowthError("Capability gap execution history is corrupt.")
        if any(item.get("event_id") == event_id for item in history if isinstance(item, dict)):
            return gap
        if len(history) >= 20:
            raise CapabilityGrowthError("Capability gap execution history is full.")
        history.append({"event_id": event_id, **event})
        gap["execution_history"] = history
        gap["updated_at_ms"] = int(time.time() * 1000)
        gap["integrity"] = _digest({key: value for key, value in gap.items() if key != "integrity"})
        encoded = _canonical(gap) + b"\\n"
        fd, temporary = tempfile.mkstemp(prefix=".gap-", dir=gaps_root)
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
        return gap



    def package_candidate(self, gap_id: str, *, manifest: dict, workspace: Path,
                          changed_files: list[str]) -> dict:
        """Create a deterministic, bounded source-and-test bundle from an isolated workspace."""
        if not isinstance(manifest, dict) or set(manifest) != {
            "name", "version", "description", "required_scopes"
        }:
            raise CapabilityGrowthError("Candidate manifest fields are not canonical.")
        if (not isinstance(changed_files, list) or not 2 <= len(changed_files) <= 32
                or any(not isinstance(item, str) for item in changed_files)):
            raise CapabilityGrowthError("A candidate must contain 2–32 changed source and test file paths.")
        try:
            root = Path(workspace).resolve(strict=True)
        except OSError as exc:
            raise CapabilityGrowthError("Candidate workspace is unavailable.") from exc
        if not root.is_dir() or Path(workspace).is_symlink():
            raise CapabilityGrowthError("Candidate workspace must be a real directory.")
        selected: list[tuple[str, bytes]] = []
        total = 0
        has_source = False
        has_test = False
        for relative in sorted(set(changed_files)):
            if not isinstance(relative, str) or not relative or "\\" in relative:
                raise CapabilityGrowthError("Candidate file path is invalid.")
            rel = Path(relative)
            if rel.is_absolute() or any(part in ("", ".", "..", ".git") for part in rel.parts):
                raise CapabilityGrowthError("Candidate file path escapes the approved workspace.")
            if re.search(r"(^|/)(\.env([^/]*)?|secrets?([^/]*)?|credentials?([^/]*)?|local\.properties|gradle\.properties|google-services\.json|id_rsa|id_ed25519)(/|$)|\.(pem|key|p12|pfx|keystore|jks)$", relative, re.I):
                raise CapabilityGrowthError("Candidate bundle cannot contain secrets or signing material.")
            source = root / rel
            if source.is_symlink():
                raise CapabilityGrowthError("Candidate bundle cannot contain symbolic links.")
            try:
                resolved = source.resolve(strict=True)
                resolved.relative_to(root)
            except (OSError, ValueError) as exc:
                raise CapabilityGrowthError("Candidate file is missing or outside the approved workspace.") from exc
            if not resolved.is_file():
                raise CapabilityGrowthError("Candidate entries must be regular files.")
            data = resolved.read_bytes()
            total += len(data)
            if not data or len(data) > 2 * 1024 * 1024 or total > 10 * 1024 * 1024:
                raise CapabilityGrowthError("Candidate bundle exceeds its per-file or total size limit.")
            selected.append((rel.as_posix(), data))
            lower = rel.as_posix().lower()
            is_test = lower.startswith("tests/") or "/test/" in lower or lower.startswith("test_") or ".test." in lower
            has_test = has_test or is_test
            has_source = has_source or not is_test
        if len(selected) != len(set(changed_files)) or not has_source or not has_test:
            raise CapabilityGrowthError("Candidate bundle must contain distinct production source and regression-test files.")

        artifact_root = _safe_store(self.root / "artifacts")
        artifact = artifact_root / (gap_id + ".zip")
        if artifact.is_symlink():
            raise CapabilityGrowthError("Candidate artifact path cannot be a symbolic link.")
        fd, temporary = tempfile.mkstemp(prefix=".candidate-", suffix=".zip", dir=artifact_root)
        os.close(fd)
        try:
            with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
                for relative, data in selected:
                    info = zipfile.ZipInfo(relative, date_time=(1980, 1, 1, 0, 0, 0))
                    info.compress_type = zipfile.ZIP_DEFLATED
                    info.external_attr = (stat.S_IFREG | 0o600) << 16
                    archive.writestr(info, data)
            os.chmod(temporary, 0o600)
            os.replace(temporary, artifact)
        finally:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass
        digest = hashlib.sha256(artifact.read_bytes()).hexdigest()
        complete_manifest = dict(manifest, artifact_sha256=digest)
        return self.bind_candidate(
            gap_id, manifest=complete_manifest, artifact_path=artifact, allowed_root=artifact_root
        )

    def bind_candidate(self, gap_id: str, *, manifest: dict, artifact_path: Path,
                       allowed_root: Path) -> dict:
        """Bind an evaluator gap to a real, digest-verified candidate artifact.

        The artifact must be a regular file beneath the executor's approved
        workspace. This creates only a proposed registry record; research,
        trusted sandbox validation, owner approval and permissions remain
        independent lifecycle gates.
        """
        if not isinstance(gap_id, str) or not re.fullmatch(r"[0-9a-f]{24}", gap_id):
            raise CapabilityGrowthError("Capability gap identifier is invalid.")
        gaps_root = self.root / "gaps"
        path = gaps_root / (gap_id + ".json")
        if path.is_symlink() or not path.is_file():
            raise CapabilityGrowthError("Capability gap does not exist as a regular record.")
        try:
            gap = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise CapabilityGrowthError("Capability gap record is unreadable.") from exc
        if not isinstance(gap, dict) or gap.get("integrity") != _digest(
            {key: value for key, value in gap.items() if key != "integrity"}
        ):
            raise CapabilityGrowthError("Capability gap record integrity check failed.")
        if gap.get("status") not in ("identified", "candidate_proposed"):
            raise CapabilityGrowthError("Capability gap is not eligible for candidate binding.")

        try:
            root = Path(allowed_root).resolve(strict=True)
            candidate = Path(artifact_path)
            if candidate.is_symlink():
                raise CapabilityGrowthError("Capability artifact cannot be a symbolic link.")
            resolved = candidate.resolve(strict=True)
            resolved.relative_to(root)
        except (OSError, ValueError) as exc:
            raise CapabilityGrowthError("Capability artifact must exist inside the approved executor workspace.") from exc
        if not resolved.is_file() or resolved.stat().st_size < 1 or resolved.stat().st_size > 10 * 1024 * 1024:
            raise CapabilityGrowthError("Capability artifact must be a non-empty regular file within the 10 MiB limit.")
        actual_digest = hashlib.sha256(resolved.read_bytes()).hexdigest()
        if not isinstance(manifest, dict) or manifest.get("artifact_sha256") != actual_digest:
            raise CapabilityGrowthError("Capability manifest digest does not match the actual artifact bytes.")
        if gap.get("status") == "candidate_proposed":
            existing_name = gap.get("capability_name")
            if existing_name != manifest.get("name"):
                raise CapabilityGrowthError("Capability gap is already bound to a different candidate.")
            existing = self._read(existing_name)
            if existing.get("artifact_sha256") != actual_digest:
                raise CapabilityGrowthError("Capability gap retry produced a different artifact digest.")
            return {"gap": gap, "capability": existing}
        record = self.propose(manifest)
        gap["status"] = "candidate_proposed"
        gap["artifact_sha256"] = actual_digest
        gap["capability_name"] = record["name"]
        gap["capability_version"] = record["version"]
        gap["updated_at_ms"] = int(time.time() * 1000)
        gap["integrity"] = _digest({key: value for key, value in gap.items() if key != "integrity"})
        encoded = _canonical(gap) + b"\n"
        fd, temporary = tempfile.mkstemp(prefix=".gap-", dir=gaps_root)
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
        return {"gap": gap, "capability": record}

    def list_gaps(self) -> list[dict]:
        """Return integrity-checked evaluator gaps without implying implementation."""
        gaps_root = self.root / "gaps"
        if not gaps_root.exists():
            return []
        if gaps_root.is_symlink() or not gaps_root.is_dir():
            raise CapabilityGrowthError("Capability gap registry is unsafe.")
        records = []
        for path in sorted(gaps_root.glob("*.json")):
            if path.is_symlink() or not path.is_file() or path.stat().st_size > _MAX_RECORD_BYTES:
                raise CapabilityGrowthError("Capability gap registry contains an unsafe record.")
            try:
                record = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise CapabilityGrowthError("Capability gap record is unreadable.") from exc
            if not isinstance(record, dict) or record.get("integrity") != _digest(
                {key: value for key, value in record.items() if key != "integrity"}
            ):
                raise CapabilityGrowthError("Capability gap record integrity check failed.")
            records.append(record)
        return records

    def list_records(self) -> list[dict]:
        records = []
        for path in sorted(self.root.glob("*.json")):
            if path.is_symlink() or not path.is_file():
                raise CapabilityGrowthError("Capability registry contains an unsafe filesystem entry.")
            records.append(self._read(path.stem))
        return records
