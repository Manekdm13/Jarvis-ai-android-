import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sandbox.firecracker_host.guest_credentials import GuestCredentialDiskBuilder, GuestCredentialError


_CERT = b"-----BEGIN CERTIFICATE-----\nfixture\n-----END CERTIFICATE-----\n"
_KEY = b"-----BEGIN PRIVATE KEY-----\nfixture\n-----END PRIVATE KEY-----\n"
_CREDENTIALS = {
    "guest.crt": _CERT,
    "guest.key": _KEY,
    "host-ca.crt": _CERT,
    "host-client.crt": _CERT,
}


class GuestCredentialDiskBuilderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.attempt = self.root / "attempt"
        self.attempt.mkdir(mode=0o700)
        self.commands = []
        self.ownership = []

    def tearDown(self):
        self.temp.cleanup()

    def fake_runner(self, argv, **kwargs):
        self.commands.append((argv, kwargs))
        if argv[0].endswith("mke2fs"):
            source = Path(argv[argv.index("-d") + 1])
            self.assertEqual({"guest.crt", "guest.key", "host-ca.crt", "host-client.crt"},
                             {item.name for item in source.iterdir()})
            self.assertEqual(0o400, (source / "guest.key").stat().st_mode & 0o777)
            self.assertEqual(0o444, (source / "guest.crt").stat().st_mode & 0o777)
            Path(argv[-1]).write_bytes(b"mock ext4 credential image")

    def fake_chown(self, path, uid, gid):
        self.ownership.append((str(path), uid, gid))

    def test_builds_ephemeral_guest_owned_credential_image(self):
        builder = GuestCredentialDiskBuilder(
            credential_provider=lambda _request: _CREDENTIALS,
            runner=self.fake_runner,
            expected_owner_uid=self.root.stat().st_uid,
        )
        with patch("sandbox.firecracker_host.guest_credentials.os.chown", side_effect=self.fake_chown), \
             patch("sandbox.firecracker_host.guest_credentials.os.fchown", side_effect=self.fake_chown):
            image = Path(builder.build(request={"attempt_id": "attempt-1"}, attempt_directory=str(self.attempt)))
        self.assertTrue(image.is_file())
        self.assertEqual(0o440, image.stat().st_mode & 0o777)
        self.assertTrue(any("root_owner=10001:10001" in arg for argv, _ in self.commands for arg in argv))
        self.assertEqual(2, len(self.ownership))
        self.assertTrue(all(uid == 10001 and gid == 10001 for _, uid, gid in self.ownership))
        self.assertFalse(any(path.name.startswith(".credentials-") for path in self.attempt.iterdir()))

    def test_rejects_missing_or_extra_credential_fields_before_writing(self):
        for supplied in ({}, dict(_CREDENTIALS, extra=b"not allowed")):
            builder = GuestCredentialDiskBuilder(
                credential_provider=lambda _request, value=supplied: value,
                runner=self.fake_runner,
                expected_owner_uid=self.root.stat().st_uid,
            )
            with self.assertRaises(GuestCredentialError):
                builder.build(request={}, attempt_directory=str(self.attempt))
        self.assertEqual([], self.commands)
        self.assertEqual([], list(self.attempt.iterdir()))

    def test_rejects_non_pem_private_key(self):
        invalid = dict(_CREDENTIALS, **{"guest.key": b"not a private key"})
        builder = GuestCredentialDiskBuilder(
            credential_provider=lambda _request: invalid,
            runner=self.fake_runner,
            expected_owner_uid=self.root.stat().st_uid,
        )
        with self.assertRaises(GuestCredentialError):
            builder.build(request={}, attempt_directory=str(self.attempt))
        self.assertEqual([], self.commands)

    def test_rejects_non_private_attempt_directory(self):
        self.attempt.chmod(0o755)
        builder = GuestCredentialDiskBuilder(
            credential_provider=lambda _request: _CREDENTIALS,
            runner=self.fake_runner,
            expected_owner_uid=self.root.stat().st_uid,
        )
        with self.assertRaises(GuestCredentialError):
            builder.build(request={}, attempt_directory=str(self.attempt))
        self.assertEqual([], self.commands)


if __name__ == "__main__":
    unittest.main()
