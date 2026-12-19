"""Pinned Android ES256 owner-key verification for the dedicated Firecracker host.

This adapter uses the system OpenSSL implementation for ECDSA P-256/SHA-256.
It reads only an administrator-pinned public JWK; private key material is
neither accepted nor loaded by this module.
"""
from __future__ import annotations

import base64
import binascii
import json
import hashlib
import os
import re
import shutil
import stat
import subprocess
import tempfile
from pathlib import Path
from typing import Any


_CONFIG_FIELDS = {"schema_version", "owner_id", "signing_key_id", "public_key_jwk"}
_JWK_FIELDS = {"kty", "crv", "x", "y", "use", "alg", "kid"}
_OWNER_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_KEY_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_B64URL = re.compile(r"^[A-Za-z0-9_-]+$")
_MAX_CONFIG_BYTES = 16 * 1024
_MAX_SIGNED_PAYLOAD_BYTES = 64 * 1024


class OwnerSignatureError(ValueError):
    """Pinned owner key configuration or ES256 verification is invalid."""


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    value: dict[str, Any] = {}
    for key, item in pairs:
        if key in value:
            raise OwnerSignatureError("Owner key configuration contains duplicate JSON keys.")
        value[key] = item
    return value


def _decode_coordinate(value: Any, field: str) -> bytes:
    if not isinstance(value, str) or not _B64URL.fullmatch(value):
        raise OwnerSignatureError(f"P-256 JWK coordinate {field} is malformed.")
    try:
        decoded = base64.b64decode(
            value + "=" * (-len(value) % 4), altchars=b"-_", validate=True
        )
    except (ValueError, binascii.Error) as exc:
        raise OwnerSignatureError(f"P-256 JWK coordinate {field} is not valid base64url.") from exc
    if len(decoded) != 32 or base64.urlsafe_b64encode(decoded).rstrip(b"=").decode("ascii") != value:
        raise OwnerSignatureError(f"P-256 JWK coordinate {field} must be 32 canonical bytes.")
    return decoded


def _spki_der_from_jwk(jwk: dict[str, Any], *, signing_key_id: str) -> bytes:
    if not isinstance(jwk, dict) or set(jwk) != _JWK_FIELDS:
        raise OwnerSignatureError("Pinned owner JWK must contain only the exact public ES256 fields.")
    if (jwk.get("kty") != "EC" or jwk.get("crv") != "P-256"
            or jwk.get("use") != "sig" or jwk.get("alg") != "ES256"
            or jwk.get("kid") != signing_key_id):
        raise OwnerSignatureError("Pinned owner JWK algorithm, curve, use, or key ID is invalid.")
    x = _decode_coordinate(jwk.get("x"), "x")
    y = _decode_coordinate(jwk.get("y"), "y")

    # SubjectPublicKeyInfo for id-ecPublicKey / prime256v1 with an uncompressed
    # SEC1 point (04 || X || Y). OpenSSL independently validates the EC point.
    algorithm_identifier = bytes.fromhex(
        "301306072a8648ce3d020106082a8648ce3d030107"
    )
    bit_string = b"\x03\x42\x00\x04" + x + y
    content = algorithm_identifier + bit_string
    if len(content) >= 128:
        raise OwnerSignatureError("Unexpected P-256 SubjectPublicKeyInfo length.")
    return b"\x30" + bytes([len(content)]) + content


def _canonical_der_ecdsa(value: bytes) -> bool:
    if len(value) not in range(8, 73) or value[0] != 0x30 or value[1] != len(value) - 2:
        return False
    offset = 2
    for _ in range(2):
        if offset + 2 > len(value) or value[offset] != 0x02:
            return False
        length = value[offset + 1]
        offset += 2
        if length < 1 or length > 33 or offset + length > len(value):
            return False
        first = value[offset]
        if first & 0x80:
            return False
        if length > 1 and first == 0 and not (value[offset + 1] & 0x80):
            return False
        if length == 33 and (first != 0 or not (value[offset + 1] & 0x80)):
            return False
        if not any(value[offset:offset + length]):
            return False
        offset += length
    return offset == len(value)


def _write_private_temp_file(path: Path, content: bytes) -> None:
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags, 0o600)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb", closefd=False) as stream:
            stream.write(content)
            stream.flush()
            os.fsync(fd)
    finally:
        os.close(fd)


class PinnedP256OwnerVerifier:
    """Callable owner-signature verifier backed by one administrator-pinned ES256 JWK."""

    def __init__(
        self,
        *,
        owner_id: str,
        signing_key_id: str,
        public_key_jwk: dict[str, Any],
        openssl_binary: str | None = None,
        max_payload_bytes: int = _MAX_SIGNED_PAYLOAD_BYTES,
        verification_timeout_seconds: float = 5.0,
    ):
        if not isinstance(owner_id, str) or not _OWNER_ID.fullmatch(owner_id):
            raise OwnerSignatureError("Pinned owner ID is invalid.")
        if not isinstance(signing_key_id, str) or not _KEY_ID.fullmatch(signing_key_id):
            raise OwnerSignatureError("Pinned owner signing-key ID is invalid.")
        if (isinstance(max_payload_bytes, bool) or not isinstance(max_payload_bytes, int)
                or not 1 <= max_payload_bytes <= _MAX_SIGNED_PAYLOAD_BYTES
                or isinstance(verification_timeout_seconds, bool)
                or not isinstance(verification_timeout_seconds, (int, float))
                or not 0.1 <= verification_timeout_seconds <= 10):
            raise OwnerSignatureError("Owner verifier bounds are invalid.")

        executable = openssl_binary or shutil.which("openssl")
        if not isinstance(executable, str) or not executable:
            raise OwnerSignatureError("The system OpenSSL executable is required for ES256 verification.")
        resolved = Path(executable).resolve(strict=True)
        info = resolved.stat(follow_symlinks=False)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0
                or stat.S_IMODE(info.st_mode) & 0o022 or not os.access(resolved, os.X_OK)):
            raise OwnerSignatureError("OpenSSL verifier binary must be a root-owned, non-writable executable.")

        spki_der = _spki_der_from_jwk(public_key_jwk, signing_key_id=signing_key_id)
        derived_key_id = "jarvis-owner-p256-" + hashlib.sha256(spki_der).hexdigest()[:24]
        if signing_key_id != derived_key_id:
            raise OwnerSignatureError(
                "Pinned signing-key ID does not match the fingerprint-derived Android owner key ID."
            )

        self.owner_id = owner_id
        self.signing_key_id = signing_key_id
        self.max_payload_bytes = max_payload_bytes
        self.verification_timeout_seconds = verification_timeout_seconds
        self.openssl_binary = str(resolved)
        self._public_key_pem = (
            b"-----BEGIN PUBLIC KEY-----\n"
            + base64.encodebytes(spki_der)
            + b"-----END PUBLIC KEY-----\n"
        )
        self._validate_pinned_public_key()

    @staticmethod
    def _run_openssl(arguments: list[str], *, timeout: float) -> subprocess.CompletedProcess[bytes]:
        return subprocess.run(
            arguments,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
            check=False,
            close_fds=True,
            env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"},
        )

    def _validate_pinned_public_key(self) -> None:
        try:
            with tempfile.TemporaryDirectory(prefix="jarvis-owner-key-") as directory:
                key_path = Path(directory) / "owner-public.pem"
                _write_private_temp_file(key_path, self._public_key_pem)
                result = self._run_openssl(
                    [self.openssl_binary, "pkey", "-pubin", "-in", str(key_path), "-noout", "-pubcheck"],
                    timeout=self.verification_timeout_seconds,
                )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise OwnerSignatureError("Pinned owner public key could not be validated by OpenSSL.") from exc
        if result.returncode != 0:
            raise OwnerSignatureError("Pinned owner JWK is not a valid P-256 public key.")

    def __call__(self, payload: bytes, signature: str, key_id: str) -> bool:
        if (key_id != self.signing_key_id or not isinstance(payload, bytes)
                or not 1 <= len(payload) <= self.max_payload_bytes
                or not isinstance(signature, str) or not 1 <= len(signature) <= 128
                or not _B64URL.fullmatch(signature)):
            return False
        try:
            der_signature = base64.b64decode(
                signature + "=" * (-len(signature) % 4), altchars=b"-_", validate=True
            )
        except (ValueError, binascii.Error):
            return False
        if (base64.urlsafe_b64encode(der_signature).rstrip(b"=").decode("ascii") != signature
                or not _canonical_der_ecdsa(der_signature)):
            return False

        try:
            with tempfile.TemporaryDirectory(prefix="jarvis-owner-verify-") as directory:
                root = Path(directory)
                key_path = root / "owner-public.pem"
                payload_path = root / "approval.bin"
                signature_path = root / "approval.der"
                _write_private_temp_file(key_path, self._public_key_pem)
                _write_private_temp_file(payload_path, payload)
                _write_private_temp_file(signature_path, der_signature)
                result = self._run_openssl(
                    [
                        self.openssl_binary, "dgst", "-sha256", "-verify", str(key_path),
                        "-signature", str(signature_path), str(payload_path),
                    ],
                    timeout=self.verification_timeout_seconds,
                )
        except (OSError, subprocess.TimeoutExpired):
            return False
        return result.returncode == 0 and result.stdout.strip() == b"Verified OK"


def load_pinned_owner_signature_verifier(
    path: str | os.PathLike[str],
    *,
    expected_owner_uid: int = 0,
    openssl_binary: str | None = None,
) -> PinnedP256OwnerVerifier:
    """Load a root-owned, mode-0400 public-key pin file without following symlinks."""
    config_path = Path(path)
    if (not config_path.is_absolute() or config_path.is_symlink()
            or isinstance(expected_owner_uid, bool) or not isinstance(expected_owner_uid, int)
            or expected_owner_uid < 0):
        raise OwnerSignatureError("Pinned owner key path or expected owner UID is invalid.")
    try:
        parent = config_path.parent.stat(follow_symlinks=False)
        if (not stat.S_ISDIR(parent.st_mode) or parent.st_uid != expected_owner_uid
                or stat.S_IMODE(parent.st_mode) & 0o022):
            raise OwnerSignatureError("Pinned owner key directory must be owner-controlled and private.")
        fd = os.open(config_path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except OwnerSignatureError:
        raise
    except OSError as exc:
        raise OwnerSignatureError("Pinned owner key config is missing or cannot be opened safely.") from exc

    try:
        before = os.fstat(fd)
        if (not stat.S_ISREG(before.st_mode) or before.st_uid != expected_owner_uid
                or stat.S_IMODE(before.st_mode) != 0o400 or before.st_nlink != 1
                or before.st_size < 1 or before.st_size > _MAX_CONFIG_BYTES):
            raise OwnerSignatureError("Pinned owner key config must be regular, owner-owned, mode 0400, and bounded.")
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = os.read(fd, min(4096, _MAX_CONFIG_BYTES + 1 - total))
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
            if total > _MAX_CONFIG_BYTES:
                raise OwnerSignatureError("Pinned owner key config exceeds its byte budget.")
        after = os.fstat(fd)
        if (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns) != (
            after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns
        ):
            raise OwnerSignatureError("Pinned owner key config changed while being read.")
    finally:
        os.close(fd)

    try:
        config = json.loads(b"".join(chunks).decode("utf-8"), object_pairs_hook=_unique_object)
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise OwnerSignatureError("Pinned owner key config is not valid UTF-8 JSON.") from exc
    if (not isinstance(config, dict) or set(config) != _CONFIG_FIELDS
            or type(config.get("schema_version")) is not int
            or config.get("schema_version") != 1):
        raise OwnerSignatureError("Pinned owner key config schema is invalid.")
    return PinnedP256OwnerVerifier(
        owner_id=config.get("owner_id"),
        signing_key_id=config.get("signing_key_id"),
        public_key_jwk=config.get("public_key_jwk"),
        openssl_binary=openssl_binary,
    )
