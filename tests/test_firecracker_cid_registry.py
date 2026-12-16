import os
import stat
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from sandbox.firecracker_host.cid_registry import CidRegistryError, DurableGuestCidRegistry


class DurableGuestCidRegistryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        os.chmod(self.root, 0o700)
        self.database = self.root / "guest-cids.sqlite3"

    def tearDown(self):
        self.temp.cleanup()

    def test_reservation_survives_registry_reconstruction(self):
        first = DurableGuestCidRegistry(str(self.database))
        cid = first.reserve("attempt-one")
        second = DurableGuestCidRegistry(str(self.database))
        self.assertTrue(second.is_reserved(cid))
        with self.assertRaises(CidRegistryError):
            second.reserve("attempt-one")

    def test_concurrent_reservations_are_unique_and_persistent(self):
        def reserve(index):
            return DurableGuestCidRegistry(str(self.database)).reserve(f"attempt-{index}")

        with ThreadPoolExecutor(max_workers=12) as pool:
            cids = list(pool.map(reserve, range(40)))
        self.assertEqual(len(cids), len(set(cids)))
        registry = DurableGuestCidRegistry(str(self.database))
        self.assertTrue(all(registry.is_reserved(cid) for cid in cids))

    def test_release_requires_exact_attempt_and_cid_pair(self):
        registry = DurableGuestCidRegistry(str(self.database))
        cid = registry.reserve("attempt-one")
        with self.assertRaises(CidRegistryError):
            registry.release_after_verified_teardown("attempt-two", cid)
        self.assertTrue(registry.is_reserved(cid))
        registry.release_after_verified_teardown("attempt-one", cid)
        self.assertFalse(registry.is_reserved(cid))

    def test_invalid_attempt_identity_is_rejected(self):
        registry = DurableGuestCidRegistry(str(self.database))
        for attempt in ("", "../escape", "has space", "x" * 129):
            with self.subTest(attempt=attempt), self.assertRaises(CidRegistryError):
                registry.reserve(attempt)

    def test_database_permissions_are_private(self):
        DurableGuestCidRegistry(str(self.database))
        mode = stat.S_IMODE(self.database.stat().st_mode)
        self.assertEqual(0o600, mode)

    def test_symlink_database_is_rejected(self):
        target = self.root / "target"
        target.write_text("not a database", encoding="utf-8")
        link = self.root / "linked.sqlite3"
        link.symlink_to(target)
        with self.assertRaises(CidRegistryError):
            DurableGuestCidRegistry(str(link))


if __name__ == "__main__":
    unittest.main()
