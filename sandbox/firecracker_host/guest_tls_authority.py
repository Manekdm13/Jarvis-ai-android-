"""Per-attempt issuer/runner binding for mutually authenticated guest TLS."""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
import hmac
import os
import ssl
import stat
from pathlib import Path
from typing import Any, Callable, Mapping

from .guest_credentials import GuestCredentialDiskBuilder, GuestCredentialError
from .vsock_transport import VsockGuestTransport, VsockTransportError


_REQUIRED = {"guest.crt", "guest.key", "host-ca.crt", "host-client.crt"}
_MAX_CERT_BYTES = 64 * 1024


class GuestTLSAuthorityError(RuntimeError):
    """Per-attempt guest TLS authority could not issue or use credentials."""


@dataclass(frozen=True)
class GuestRevocationContext:
    """Minimal immutable identity needed to retry CA revocation after restart."""

    attempt_id: str
    workspace_digest: str


class PerAttemptGuestTLSAuthority:
    """Bind one issuer response to both the read-only guest disk and host mTLS runner.

    The host CA, host client certificate, and private key remain on the host.
    The issuer supplies a unique guest certificate/key for each attempt. Only
    the guest certificate/key, CA certificate, and host public certificate are
    copied into the guest credential image. The host private key never crosses
    the host boundary.
    """

    def __init__(
        self,
        *,
        issuer: Callable[[Any], Mapping[str, bytes]],
        revoker: Callable[[Any, bytes], None],
        revocation_journal: Any,
        host_ca_cert_path: str,
        host_client_cert_path: str,
        host_client_key_path: str,
        expected_owner_uid: int = 0,
        guest_server_name: str = "jarvis-firecracker-guest",
        transport_factory: Callable[..., VsockGuestTransport] = VsockGuestTransport,
    ):
        if not callable(issuer) or not callable(revoker):
            raise ValueError("A trusted per-attempt issuer and revoker are mandatory.")
        journal_methods = (
            "begin_guest_revocation",
            "begin_guest_revocation",
            "record_pending_guest_revocation",
            "get_pending_guest_revocation",
            "list_pending_guest_revocations",
            "clear_pending_guest_revocation",
        )
        if any(not callable(getattr(revocation_journal, name, None)) for name in journal_methods):
            raise ValueError("A durable guest certificate revocation journal is mandatory.")
        if (isinstance(expected_owner_uid, bool) or not isinstance(expected_owner_uid, int)
                or expected_owner_uid < 0):
            raise ValueError("Expected host TLS material owner UID must be a non-negative integer.")
        # Set the ownership policy before validating any trust files; the
        # validator reads this attribute while checking the CA and host identity.
        self.expected_owner_uid = expected_owner_uid
        self.host_ca_cert_path = self._trusted_host_file(host_ca_cert_path, private=False)
        self.host_client_cert_path = self._trusted_host_file(host_client_cert_path, private=False)
        self.host_client_key_path = self._trusted_host_file(host_client_key_path, private=True)
        self.guest_server_name = guest_server_name
        self.issuer = issuer
        self.revoker = revoker
        self.revocation_journal = revocation_journal
        self.transport_factory = transport_factory
        self._host_ca_bytes = Path(self.host_ca_cert_path).read_bytes()
        self._host_client_cert_bytes = Path(self.host_client_cert_path).read_bytes()
        self._issued: dict[str, tuple[str, dict[str, bytes]]] = {}

    def _trusted_host_file(self, value: str, *, private: bool) -> str:
        path = Path(value)
        if not path.is_absolute() or path.is_symlink() or not path.is_file():
            raise GuestTLSAuthorityError("Host TLS trust material must be an absolute regular file.")
        info = path.stat(follow_symlinks=False)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != self.expected_owner_uid
                or (info.st_mode & 0o022) or (private and (info.st_mode & 0o077))):
            raise GuestTLSAuthorityError("Host TLS trust material ownership or permissions are unsafe.")
        return str(path)

    @staticmethod
    def _field(request: Any, name: str) -> Any:
        if isinstance(request, dict):
            return request.get(name)
        return getattr(request, name, None)

    def _validated_material(self, supplied: Any) -> dict[str, bytes]:
        if not isinstance(supplied, Mapping) or set(supplied) != _REQUIRED:
            raise GuestTLSAuthorityError("Guest issuer returned a non-canonical credential set.")
        material: dict[str, bytes] = {}
        for name, value in supplied.items():
            if not isinstance(value, bytes) or not 1 <= len(value) <= _MAX_CERT_BYTES or b"\x00" in value:
                raise GuestTLSAuthorityError("Guest issuer returned empty, oversized, or invalid credential bytes.")
            material[name] = value
        if not hmac.compare_digest(material["host-ca.crt"], self._host_ca_bytes):
            raise GuestTLSAuthorityError("Issuer host CA differs from the pinned host trust root.")
        if not hmac.compare_digest(material["host-client.crt"], self._host_client_cert_bytes):
            raise GuestTLSAuthorityError("Issuer host client certificate differs from the host TLS identity.")
        if not material["guest.crt"].lstrip().startswith(b"-----BEGIN CERTIFICATE-----"):
            raise GuestTLSAuthorityError("Issuer guest certificate is not PEM encoded.")
        if not material["guest.key"].lstrip().startswith((
            b"-----BEGIN PRIVATE KEY-----",
            b"-----BEGIN RSA PRIVATE KEY-----",
            b"-----BEGIN EC PRIVATE KEY-----",
        )):
            raise GuestTLSAuthorityError("Issuer guest private key is not PEM encoded.")
        return material

    def _validated_issued_material(self, request: Any) -> dict[str, bytes]:
        try:
            supplied = self.issuer(request)
        except Exception as exc:
            raise GuestTLSAuthorityError("Trusted guest certificate issuer failed.") from exc
        if not isinstance(supplied, Mapping) or set(supplied) != _REQUIRED:
            raise GuestTLSAuthorityError("Guest issuer returned a non-canonical credential set.")
        material: dict[str, bytes] = {}
        for name, value in supplied.items():
            if not isinstance(value, bytes) or not 1 <= len(value) <= _MAX_CERT_BYTES or b"\\x00" in value:
                raise GuestTLSAuthorityError("Guest issuer returned empty, oversized, or invalid credential bytes.")
            material[name] = value
        if not hmac.compare_digest(material["host-ca.crt"], self._host_ca_bytes):
            raise GuestTLSAuthorityError("Issuer host CA differs from the pinned host trust root.")
        if not hmac.compare_digest(material["host-client.crt"], self._host_client_cert_bytes):
            raise GuestTLSAuthorityError("Issuer host client certificate differs from the host TLS identity.")
        if (not material["guest.crt"].lstrip().startswith(b"-----BEGIN CERTIFICATE-----")
                or b"-----END CERTIFICATE-----" not in material["guest.crt"]):
            raise GuestTLSAuthorityError("Issuer guest certificate is not PEM encoded.")
        if not material["guest.key"].lstrip().startswith((
            b"-----BEGIN PRIVATE KEY-----",
            b"-----BEGIN RSA PRIVATE KEY-----",
            b"-----BEGIN EC PRIVATE KEY-----",
        )):
            raise GuestTLSAuthorityError("Issuer guest private key is not PEM encoded.")
        return material

    def _material(self, request: Any) -> dict[str, bytes]:
        attempt_id = self._field(request, "attempt_id")
        workspace_digest = self._field(request, "workspace_digest")
        if (not isinstance(attempt_id, str) or not attempt_id
                or not isinstance(workspace_digest, str) or len(workspace_digest) != 64):
            raise GuestTLSAuthorityError("Credential request lacks a bound attempt and workspace identity.")
        cached = self._issued.get(attempt_id)
        if cached is not None:
            if cached[0] != workspace_digest:
                raise GuestTLSAuthorityError("Attempt identity was reused for a different workspace digest.")
            return cached[1]
        try:
            pending_certificate = self.revocation_journal.get_pending_guest_revocation(
                attempt_id, workspace_digest,
            )
        except Exception as exc:
            raise GuestTLSAuthorityError(
                "Could not inspect durable guest revocation state; startup reconciliation is required."
            ) from exc
        if pending_certificate is not None:
            raise GuestTLSAuthorityError(
                "Attempt has a pending guest certificate revocation; startup recovery must complete before credential issuance."
            )
        try:
            self.revocation_journal.begin_guest_revocation(attempt_id, workspace_digest)
        except Exception as exc:
            raise GuestTLSAuthorityError("Could not durably record guest certificate issuance intent.") from exc
        # The CA issuer MUST be idempotent by attempt_id and return the same
        # certificate/key pair on retries. Persist intent before calling CA so
        # a lost response can be reconciled after process restart.
        material = self._validated_issued_material(request)
        try:
            self.revocation_journal.record_pending_guest_revocation(
                attempt_id, workspace_digest, material["guest.crt"],
            )
        except Exception as exc:
            # Keep the 'issuing' intent. Startup will re-query the same CA
            # issuance and persist its public certificate before revocation.
            raise GuestTLSAuthorityError(
                "Could not persist guest revocation state; attempt remains quarantined for startup reconciliation."
            ) from exc
        self._issued[attempt_id] = (workspace_digest, material)
        return material

    def disk_builder(self) -> GuestCredentialDiskBuilder:
        return GuestCredentialDiskBuilder(
            credential_provider=self._material,
            expected_owner_uid=self.expected_owner_uid,
        )

    def guest_runner(self, request: Any, vm: Any) -> dict[str, Any]:
        material = self._material(request)
        try:
            guest_der = ssl.PEM_cert_to_DER_cert(material["guest.crt"].decode("ascii"))
            guest_pin = hashlib.sha256(guest_der).hexdigest()
            context = ssl.create_default_context(
                ssl.Purpose.SERVER_AUTH, cafile=self.host_ca_cert_path
            )
            context.minimum_version = ssl.TLSVersion.TLSv1_2
            context.load_cert_chain(
                certfile=self.host_client_cert_path,
                keyfile=self.host_client_key_path,
            )
            limits = self._field(request, "limits")
            if not isinstance(limits, dict):
                raise GuestTLSAuthorityError("Attempt resource limits are missing.")
            wall_clock_ms = limits.get("wall_clock_ms")
            output_budget = limits.get("output_bytes")
            if (isinstance(wall_clock_ms, bool) or not isinstance(wall_clock_ms, int)
                    or not 1000 <= wall_clock_ms <= 60 * 60 * 1000
                    or isinstance(output_budget, bool) or not isinstance(output_budget, int)
                    or not 1 <= output_budget <= 64 * 1024 * 1024):
                raise GuestTLSAuthorityError("Approved wall-clock or output budget is outside hard bounds.")
            # The current guest transport caps one response at 64 KiB and the
            # guest profile is intentionally limited to a 60-second command.
            timeout = min(60, wall_clock_ms // 1000)
            attempt_id = self._field(request, "attempt_id")
            workspace_digest = self._field(request, "workspace_digest")
            profile = self._field(request, "command_profile")
            if not isinstance(profile, str) or not profile:
                raise GuestTLSAuthorityError("Attempt command profile is missing.")
            guest_request = {
                "schema_version": 1,
                "attempt_id": attempt_id,
                "workspace_digest": workspace_digest,
                "command_profile": profile,
                "timeout_seconds": timeout,
            }
            transport = self.transport_factory(
                tls_context=context,
                expected_guest_cert_sha256=guest_pin,
                guest_server_name=self.guest_server_name,
                timeout_seconds=float(timeout),
            )
            socket_path = str(Path(vm.jail_root) / "vsock.sock")
            return transport.run(
                vsock_uds_path=socket_path,
                guest_port=4050,
                request=guest_request,
            )
        except (OSError, ssl.SSLError, UnicodeError, ValueError, VsockTransportError) as exc:
            raise GuestTLSAuthorityError("Authenticated per-attempt guest transport failed.") from exc

    def release(self, request: Any) -> None:
        attempt_id = self._field(request, "attempt_id")
        workspace_digest = self._field(request, "workspace_digest")
        if (not isinstance(attempt_id, str) or not attempt_id
                or not isinstance(workspace_digest, str) or len(workspace_digest) != 64):
            raise GuestTLSAuthorityError("Revocation request lacks a bound attempt and workspace identity.")

        cached = self._issued.get(attempt_id)
        if cached is not None:
            if cached[0] != workspace_digest:
                raise GuestTLSAuthorityError("Revocation attempt identity was reused for a different workspace.")
            certificate = cached[1]["guest.crt"]
        else:
            try:
                certificate = self.revocation_journal.get_pending_guest_revocation(
                    attempt_id, workspace_digest,
                )
            except Exception as exc:
                raise GuestTLSAuthorityError("Could not load durable guest certificate revocation state.") from exc
            if certificate is None:
                return

        try:
            self.revoker(request, certificate)
        except Exception as exc:
            # Keep the durable record. The CA revoker must be idempotent for
            # the exact (attempt_id, certificate) pair to tolerate lost replies.
            raise GuestTLSAuthorityError("Guest certificate revocation failed; attempt must remain quarantined.") from exc

        certificate_sha256 = hashlib.sha256(certificate).hexdigest()
        try:
            self.revocation_journal.clear_pending_guest_revocation(
                attempt_id, workspace_digest, certificate_sha256,
            )
        except Exception as exc:
            # CA success followed by local clear failure is handled by safely
            # retrying the same idempotent revocation after restart.
            raise GuestTLSAuthorityError(
                "Guest certificate was revoked but its durable journal could not be cleared; retry is required."
            ) from exc
        self._issued.pop(attempt_id, None)

    def recover_pending_revocations(self) -> int:
        """Recover interrupted CA issuance and revoke all pending certificates before startup."""
        try:
            pending = self.revocation_journal.list_pending_guest_revocations()
        except Exception as exc:
            raise GuestTLSAuthorityError("Could not enumerate durable guest revocations at startup.") from exc
        recovered = 0
        for record in pending:
            if not isinstance(record, dict):
                raise GuestTLSAuthorityError("Durable guest revocation journal returned malformed metadata.")
            attempt_id = record.get("attempt_id")
            workspace_digest = record.get("workspace_digest")
            state = record.get("revocation_state")
            if (not isinstance(attempt_id, str) or not attempt_id
                    or not isinstance(workspace_digest, str) or len(workspace_digest) != 64
                    or any(ch not in "0123456789abcdef" for ch in workspace_digest)):
                raise GuestTLSAuthorityError("Durable guest revocation journal contains an invalid attempt identity.")
            context = GuestRevocationContext(attempt_id, workspace_digest)
            if state == "issuing":
                # The previous process may have lost the CA response after it
                # committed issuance. Re-query the idempotent CA by attempt ID,
                # validate trust material, and persist only the public cert.
                material = self._validated_issued_material(context)
                try:
                    self.revocation_journal.record_pending_guest_revocation(
                        attempt_id, workspace_digest, material["guest.crt"],
                    )
                except Exception as exc:
                    raise GuestTLSAuthorityError(
                        "Could not persist recovered guest certificate; host startup remains blocked."
                    ) from exc
            elif state != "revoking":
                raise GuestTLSAuthorityError("Durable guest revocation journal has an unknown state.")
            self.release(context)
            recovered += 1
        return recovered
