import unittest

from sandbox.firecracker_host.firecracker_api import FirecrackerAPI, FirecrackerAPIError


class RecordingAPI(FirecrackerAPI):
    def __init__(self):
        self.calls = []

    def request(self, method, path, body=None):
        self.calls.append((method, path, body))
        return {}


class FirecrackerVsockAPIConfigTests(unittest.TestCase):
    def test_vsock_is_configured_before_instance_start(self):
        api = RecordingAPI()
        api.configure_and_start(
            vcpu_count=1,
            memory_mib=256,
            boot_args="console=ttyS0",
            tap_name="tap-test",
            vsock_path="/vsock.sock",
            guest_cid=3,
        )
        boot = next(call[2] for call in api.calls if call[1] == "/boot-source")
        self.assertEqual(boot["initrd_path"], "/initrd")
        paths = [call[1] for call in api.calls]
        self.assertLess(paths.index("/vsock"), paths.index("/actions"))
        self.assertEqual(api.calls[paths.index("/vsock")][2], {
            "guest_cid": 3,
            "uds_path": "/vsock.sock",
        })

    def test_attaches_workspace_read_only_and_output_writable_before_start(self):
        api = RecordingAPI()
        api.configure_and_start(
            vcpu_count=1,
            memory_mib=256,
            boot_args="console=ttyS0",
            tap_name="tap-test",
        )
        drives = {
            call[2]["drive_id"]: call[2]
            for call in api.calls if call[1].startswith("/drives/")
        }
        self.assertTrue(drives["workspace"]["is_read_only"])
        self.assertFalse(drives["output"]["is_read_only"])
        self.assertFalse(drives["workspace"]["is_root_device"])
        self.assertFalse(drives["output"]["is_root_device"])
        paths = [call[1] for call in api.calls]
        self.assertLess(paths.index("/drives/output"), paths.index("/actions"))

    def test_attaches_credentials_read_only_before_start(self):
        api = RecordingAPI()
        api.configure_and_start(
            vcpu_count=1,
            memory_mib=256,
            boot_args="console=ttyS0",
            tap_name="tap-test",
            credentials_drive_path="/credentials-drive",
        )
        credentials = next(call[2] for call in api.calls if call[1] == "/drives/credentials")
        self.assertTrue(credentials["is_read_only"])
        self.assertFalse(credentials["is_root_device"])
        paths = [call[1] for call in api.calls]
        self.assertLess(paths.index("/drives/credentials"), paths.index("/actions"))

    def test_rejects_aliased_or_parent_traversal_data_drive_paths(self):
        for workspace_path, output_path in (
            ("/workspace-drive", "/workspace-drive"),
            ("/tmp/../escape", "/output-drive"),
        ):
            api = RecordingAPI()
            with self.subTest(workspace=workspace_path, output=output_path):
                with self.assertRaises(FirecrackerAPIError):
                    api.configure_and_start(
                        vcpu_count=1,
                        memory_mib=256,
                        boot_args="console=ttyS0",
                        tap_name="tap-test",
                        workspace_drive_path=workspace_path,
                        output_drive_path=output_path,
                    )
                self.assertEqual(api.calls, [])

    def test_rejects_aliased_or_traversing_credentials_drive_path(self):
        for path in ("/workspace-drive", "/tmp/../credentials-drive"):
            api = RecordingAPI()
            with self.subTest(path=path):
                with self.assertRaises(FirecrackerAPIError):
                    api.configure_and_start(
                        vcpu_count=1,
                        memory_mib=256,
                        boot_args="console=ttyS0",
                        tap_name="tap-test",
                        credentials_drive_path=path,
                    )
                self.assertEqual([], api.calls)

    def test_binds_attempt_and_workspace_into_trusted_kernel_arguments(self):
        api = RecordingAPI()
        digest = "a" * 64
        api.configure_and_start(
            vcpu_count=1,
            memory_mib=256,
            boot_args="console=ttyS0",
            tap_name="tap-test",
            attempt_id="attempt-123",
            workspace_digest=digest,
        )
        boot = next(call[2] for call in api.calls if call[1] == "/boot-source")
        self.assertEqual(
            boot["boot_args"],
            "console=ttyS0 jarvis.attempt_id=attempt-123 jarvis.workspace_digest=" + digest,
        )

    def test_rejects_partial_or_preinjected_guest_identity(self):
        for kwargs in (
            {"attempt_id": "attempt-1"},
            {"attempt_id": "attempt-1", "workspace_digest": "bad"},
            {"attempt_id": "attempt-1", "workspace_digest": "a" * 64,
             "boot_args": "console=ttyS0 jarvis.attempt_id=attacker"},
        ):
            api = RecordingAPI()
            args = {
                "vcpu_count": 1,
                "memory_mib": 256,
                "boot_args": "console=ttyS0",
                "tap_name": "tap-test",
            }
            args.update(kwargs)
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(FirecrackerAPIError):
                    api.configure_and_start(**args)
                self.assertEqual(api.calls, [])

    def test_rejects_invalid_guest_cid_before_api_calls(self):
        api = RecordingAPI()
        with self.assertRaises(FirecrackerAPIError):
            api.configure_and_start(
                vcpu_count=1,
                memory_mib=256,
                boot_args="console=ttyS0",
                tap_name="tap-test",
                guest_cid=True,
            )
        self.assertEqual(api.calls, [])

    def test_rejects_parent_path_in_vsock_socket(self):
        api = RecordingAPI()
        with self.assertRaises(FirecrackerAPIError):
            api.configure_and_start(
                vcpu_count=1,
                memory_mib=256,
                boot_args="console=ttyS0",
                tap_name="tap-test",
                vsock_path="/tmp/../vsock.sock",
            )
        self.assertEqual(api.calls, [])


if __name__ == "__main__":
    unittest.main()
