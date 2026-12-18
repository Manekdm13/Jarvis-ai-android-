import base64
import hashlib
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from sandbox.firecracker_host.output_quarantine import OutputQuarantineError, OutputQuarantiner


class OutputQuarantinerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / "quarantine"
        self.root.mkdir(mode=0o700)
        self.quarantiner = OutputQuarantiner(str(self.root), expected_owner_uid=os.geteuid())
        self.request = SimpleNamespace(
            attempt_id="attempt-001",
            task_id="specialist-voice",
            workspace_digest="a" * 64,
            command_profile="python-tests",
            limits={"output_bytes": 65536},
        )
        self.payload = b"Ran 3 tests\nOK\n"
        self.result = {
            "schema_version": 1,
            "attempt_id": "attempt-001",
            "exit_code": 0,
            "output_bytes": len(self.payload),
            "output_sha256": hashlib.sha256(self.payload).hexdigest(),
            "output_b64": base64.b64encode(self.payload).decode("ascii"),
        }

    def tearDown(self):
        self.temp.cleanup()

    def test_quarantines_guest_output_and_decodes_receipt_bound_evidence(self):
        manifest = self.quarantiner(self.request, self.result)
        path = Path(manifest["output_path"])
        self.assertTrue(path.is_file())
        self.assertEqual(0o400, path.stat().st_mode & 0o777)
        decoded = self.quarantiner.decode_for_workspace(
            output=manifest,
            request=self.request,
            mission={"id": "mission-001"},
            checks=["python_tests"],
            profiles=["python-tests"],
            base_revision="b" * 40,
        )
        self.assertEqual("mission-001", decoded["mission_id"])
        self.assertEqual("a" * 64, decoded["workspace_digest"])
        self.assertEqual("python_tests", decoded["results"][0]["check"])
        self.assertEqual("python-tests", decoded["results"][0]["profile"])
        self.assertEqual(self.payload.decode(), decoded["results"][0]["output"])

    def test_decodes_node_specialist_guest_profile(self):
        request = SimpleNamespace(
            attempt_id="attempt-worker",
            task_id="specialist-execution",
            workspace_digest="c" * 64,
            command_profile="worker-specialists",
            limits={"output_bytes": 65536},
        )
        payload = b"TAP version 13\\n# tests 8\\n# pass 8\\n# fail 0\\n"
        result = {
            "schema_version": 1,
            "attempt_id": request.attempt_id,
            "exit_code": 0,
            "output_bytes": len(payload),
            "output_sha256": hashlib.sha256(payload).hexdigest(),
            "output_b64": base64.b64encode(payload).decode("ascii"),
        }
        manifest = self.quarantiner(request, result)
        decoded = self.quarantiner.decode_for_workspace(
            output=manifest,
            request=request,
            mission={"id": "mission-worker"},
            checks=["worker_specialist_tests"],
            profiles=["worker-specialists"],
            base_revision="d" * 40,
        )
        self.assertEqual("worker_specialist_tests", decoded["results"][0]["check"])
        self.assertEqual("worker-specialists", decoded["results"][0]["profile"])
        self.assertEqual(payload.decode(), decoded["results"][0]["output"])

    def test_decodes_python_compile_guest_profile(self):
        request = SimpleNamespace(
            attempt_id="attempt-compile",
            task_id="specialist-compile",
            workspace_digest="e" * 64,
            command_profile="python-compile",
            limits={"output_bytes": 65536},
        )
        payload = b"Compilation completed.\\n"
        result = {
            "schema_version": 1,
            "attempt_id": request.attempt_id,
            "exit_code": 0,
            "output_bytes": len(payload),
            "output_sha256": hashlib.sha256(payload).hexdigest(),
            "output_b64": base64.b64encode(payload).decode("ascii"),
        }
        manifest = self.quarantiner(request, result)
        decoded = self.quarantiner.decode_for_workspace(
            output=manifest,
            request=request,
            mission={"id": "mission-compile"},
            checks=["python_compile"],
            profiles=["python-compile"],
            base_revision="f" * 40,
        )
        self.assertEqual("python_compile", decoded["results"][0]["check"])
        self.assertEqual("python-compile", decoded["results"][0]["profile"])

    def test_refuses_attempt_output_overwrite(self):
        self.quarantiner(self.request, self.result)
        with self.assertRaises(OutputQuarantineError):
            self.quarantiner(self.request, self.result)

    def test_rejects_output_digest_mismatch(self):
        invalid = dict(self.result, output_sha256="f" * 64)
        with self.assertRaises(OutputQuarantineError):
            self.quarantiner(self.request, invalid)

    def test_decoder_rejects_modified_or_repermissioned_artifact(self):
        manifest = self.quarantiner(self.request, self.result)
        path = Path(manifest["output_path"])
        path.chmod(0o600)
        path.write_bytes(b"tampered")
        with self.assertRaises(OutputQuarantineError):
            self.quarantiner.decode_for_workspace(
                output=manifest,
                request=self.request,
                mission={"id": "mission-001"},
                checks=["python_tests"],
                profiles=["python-tests"],
                base_revision="b" * 40,
            )

    def test_rejects_non_utf8_output_and_unsupported_profiles(self):
        invalid = dict(self.result)
        invalid_payload = b"\xff\xfe"
        invalid.update({
            "output_bytes": len(invalid_payload),
            "output_sha256": hashlib.sha256(invalid_payload).hexdigest(),
            "output_b64": base64.b64encode(invalid_payload).decode("ascii"),
        })
        with self.assertRaises(OutputQuarantineError):
            self.quarantiner(self.request, invalid)
        with self.assertRaises(OutputQuarantineError):
            self.quarantiner.decode_for_workspace(
                output={"output_path": "/tmp/none"},
                request=self.request,
                mission={"id": "mission-001"},
                checks=["worker_tests"],
                profiles=["worker-tests"],
                base_revision="b" * 40,
            )


if __name__ == "__main__":
    unittest.main()
