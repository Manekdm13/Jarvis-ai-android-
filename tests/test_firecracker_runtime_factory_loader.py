import hashlib
import os
import tempfile
import unittest
from pathlib import Path

from sandbox.firecracker_host.host_service import HostServiceError, _load_runtime_factory


class RuntimeFactoryLoaderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / "trusted"
        self.root.mkdir(mode=0o700)
        self.factory = self.root / "factory.py"
        self.source = b"def create_runtime(config):\n    return {'host_id': config['host_id']}\n"
        self.factory.write_bytes(self.source)
        self.factory.chmod(0o400)
        self.digest = hashlib.sha256(self.source).hexdigest()

    def tearDown(self):
        self.temp.cleanup()

    def load(self, path=None, digest=None, root=None):
        return _load_runtime_factory(
            str(path or self.factory),
            digest or self.digest,
            trusted_root=str(root or self.root),
            expected_owner_uid=os.geteuid(),
        )

    def test_loads_factory_from_exact_digest_verified_bytes(self):
        factory = self.load()
        self.assertEqual({"host_id": "host-1"}, factory({"host_id": "host-1"}))

    def test_rejects_runtime_factory_digest_mismatch(self):
        with self.assertRaises(HostServiceError):
            self.load(digest="f" * 64)

    def test_rejects_runtime_factory_outside_trusted_root(self):
        outside = Path(self.temp.name) / "outside.py"
        outside.write_bytes(self.source)
        outside.chmod(0o400)
        with self.assertRaises(HostServiceError):
            self.load(path=outside)

    def test_rejects_symlinked_runtime_factory(self):
        linked = self.root / "linked.py"
        linked.symlink_to(self.factory)
        with self.assertRaises(HostServiceError):
            self.load(path=linked)

    def test_rejects_writable_runtime_factory_parent(self):
        parent = self.root / "modules"
        parent.mkdir(mode=0o700)
        parent.chmod(0o777)
        nested = parent / "factory.py"
        nested.write_bytes(self.source)
        nested.chmod(0o400)
        with self.assertRaises(HostServiceError):
            self.load(path=nested)


if __name__ == "__main__":
    unittest.main()
