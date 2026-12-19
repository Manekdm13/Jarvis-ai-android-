import base64
import json
import hashlib
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from sandbox.firecracker_host.owner_signature import (
    OwnerSignatureError,
    PinnedP256OwnerVerifier,
    load_pinned_owner_signature_verifier,
)


class PinnedP256OwnerVerifierTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.openssl = shutil.which("openssl")
        if not cls.openssl:
            raise RuntimeError("OpenSSL is required by the dedicated-host owner verifier tests.")
        cls.temp = tempfile.TemporaryDirectory(prefix="jarvis-owner-verifier-tests-")
        cls.root = Path(cls.temp.name)
        cls.private_key = cls.root / "owner-private.pem"
        subprocess.run(
            [cls.openssl, "ecparam", "-name", "prime256v1", "-genkey", "-noout",
             "-out", str(cls.private_key)],
            check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        public_der = subprocess.run(
            [cls.openssl, "pkey", "-in", str(cls.private_key), "-pubout", "-outform", "DER"],
            check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        ).stdout
        point = public_der[-65:]
        if len(point) != 65 or point[0] != 0x04:
            raise RuntimeError("OpenSSL returned an unexpected P-256 public point.")
        cls.owner_id = "jarvis-owner-primary"
        cls.key_id = "jarvis-owner-p256-" + hashlib.sha256(public_der).hexdigest()[:24]
        cls.jwk = {
            "kty": "EC",
            "crv": "P-256",
            "x": base64.urlsafe_b64encode(point[1:33]).rstrip(b"=").decode("ascii"),
            "y": base64.urlsafe_b64encode(point[33:65]).rstrip(b"=").decode("ascii"),
            "use": "sig",
            "alg": "ES256",
            "kid": cls.key_id,
        }
        cls.verifier = PinnedP256OwnerVerifier(
            owner_id=cls.owner_id,
            signing_key_id=cls.key_id,
            public_key_jwk=cls.jwk,
            openssl_binary=cls.openssl,
        )

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def sign(self, payload: bytes) -> str:
        payload_path = self.root / "payload.bin"
        signature_path = self.root / "signature.der"
        payload_path.write_bytes(payload)
        subprocess.run(
            [self.openssl, "dgst", "-sha256", "-sign", str(self.private_key),
             "-out", str(signature_path), str(payload_path)],
            check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        return base64.urlsafe_b64encode(signature_path.read_bytes()).rstrip(b"=").decode("ascii")

    def valid_config(self):
        return {
            "schema_version": 1,
            "owner_id": self.owner_id,
            "signing_key_id": self.key_id,
            "public_key_jwk": self.jwk,
        }

    def write_config(self, path: Path, value, mode=0o400):
        path.write_text(json.dumps(value, separators=(",", ":")), encoding="utf-8")
        path.chmod(mode)
        return path

    def test_verifies_android_es256_der_signature(self):
        payload = b'{"attempt_id":"attempt-1","mission_id":"mission-1"}'
        signature = self.sign(payload)
        self.assertTrue(self.verifier(payload, signature, self.key_id))

    def test_rejects_wrong_payload_wrong_key_and_malformed_signatures(self):
        payload = b'{"mission_id":"mission-1"}'
        signature = self.sign(payload)
        self.assertFalse(self.verifier(payload + b" ", signature, self.key_id))
        self.assertFalse(self.verifier(payload, signature, "different-key"))
        self.assertFalse(self.verifier(payload, "not-base64url!", self.key_id))
        raw_p1363 = base64.urlsafe_b64encode(bytes(64)).rstrip(b"=").decode("ascii")
        self.assertFalse(self.verifier(payload, raw_p1363, self.key_id))

    def test_rejects_public_jwk_with_private_or_unknown_fields(self):
        private_jwk = dict(self.jwk, d="private-material")
        with self.assertRaises(OwnerSignatureError):
            PinnedP256OwnerVerifier(
                owner_id=self.owner_id, signing_key_id=self.key_id,
                public_key_jwk=private_jwk, openssl_binary=self.openssl,
            )
        unknown_field = dict(self.jwk, x5u="https://attacker.invalid/key")
        with self.assertRaises(OwnerSignatureError):
            PinnedP256OwnerVerifier(
                owner_id=self.owner_id, signing_key_id=self.key_id,
                public_key_jwk=unknown_field, openssl_binary=self.openssl,
            )

    def test_rejects_key_id_not_derived_from_pinned_public_key(self):
        fake_key_id = "jarvis-owner-p256-" + "0" * 24
        fake_jwk = dict(self.jwk, kid=fake_key_id)
        with self.assertRaises(OwnerSignatureError):
            PinnedP256OwnerVerifier(
                owner_id=self.owner_id,
                signing_key_id=fake_key_id,
                public_key_jwk=fake_jwk,
                openssl_binary=self.openssl,
            )

    def test_rejects_wrong_kid_and_malformed_coordinates(self):
        wrong_kid = dict(self.jwk, kid="other-key")
        with self.assertRaises(OwnerSignatureError):
            PinnedP256OwnerVerifier(
                owner_id=self.owner_id, signing_key_id=self.key_id,
                public_key_jwk=wrong_kid, openssl_binary=self.openssl,
            )
        bad_x = dict(self.jwk, x="short")
        with self.assertRaises(OwnerSignatureError):
            PinnedP256OwnerVerifier(
                owner_id=self.owner_id, signing_key_id=self.key_id,
                public_key_jwk=bad_x, openssl_binary=self.openssl,
            )

    def test_loads_only_private_root_owned_pin_file(self):
        config_path = self.write_config(self.root / "owner-key.json", self.valid_config())
        loaded = load_pinned_owner_signature_verifier(
            config_path, expected_owner_uid=os.geteuid(), openssl_binary=self.openssl,
        )
        payload = b'{"schema_version":1,"owner_id":"jarvis-owner-primary"}'
        self.assertTrue(loaded(payload, self.sign(payload), self.key_id))
        self.assertEqual(self.owner_id, loaded.owner_id)
        self.assertEqual(self.key_id, loaded.signing_key_id)

    def test_rejects_writable_symlink_duplicate_and_unexpected_config_fields(self):
        writable = self.write_config(self.root / "writable.json", self.valid_config(), mode=0o600)
        with self.assertRaises(OwnerSignatureError):
            load_pinned_owner_signature_verifier(
                writable, expected_owner_uid=os.geteuid(), openssl_binary=self.openssl,
            )

        original = self.write_config(self.root / "linked-original.json", self.valid_config())
        hardlink = self.root / "linked-copy.json"
        os.link(original, hardlink)
        with self.assertRaises(OwnerSignatureError):
            load_pinned_owner_signature_verifier(
                original, expected_owner_uid=os.geteuid(), openssl_binary=self.openssl,
            )

        target = self.write_config(self.root / "target.json", self.valid_config())
        link = self.root / "owner-link.json"
        link.symlink_to(target)
        with self.assertRaises(OwnerSignatureError):
            load_pinned_owner_signature_verifier(
                link, expected_owner_uid=os.geteuid(), openssl_binary=self.openssl,
            )

        duplicate = self.root / "duplicate.json"
        duplicate.write_text(
            '{"schema_version":1,"schema_version":1,"owner_id":"jarvis-owner-primary",'
            '"signing_key_id":"' + self.key_id + '","public_key_jwk":' +
            json.dumps(self.jwk) + '}',
            encoding="utf-8",
        )
        duplicate.chmod(0o400)
        with self.assertRaises(OwnerSignatureError):
            load_pinned_owner_signature_verifier(
                duplicate, expected_owner_uid=os.geteuid(), openssl_binary=self.openssl,
            )

        extra = dict(self.valid_config(), trusted_url="https://attacker.invalid")
        extra_path = self.write_config(self.root / "extra.json", extra)
        with self.assertRaises(OwnerSignatureError):
            load_pinned_owner_signature_verifier(
                extra_path, expected_owner_uid=os.geteuid(), openssl_binary=self.openssl,
            )

    def test_rejects_jwk_coordinates_that_do_not_form_a_p256_key(self):
        off_curve = dict(self.jwk, y=base64.urlsafe_b64encode(bytes(32)).rstrip(b"=").decode("ascii"))
        with self.assertRaises(OwnerSignatureError):
            PinnedP256OwnerVerifier(
                owner_id=self.owner_id, signing_key_id=self.key_id,
                public_key_jwk=off_curve, openssl_binary=self.openssl,
            )


if __name__ == "__main__":
    unittest.main()
