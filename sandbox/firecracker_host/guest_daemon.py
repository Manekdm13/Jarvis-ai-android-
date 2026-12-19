"""Single-attempt AF_VSOCK guest daemon; boot arguments bind its identity."""
from __future__ import annotations

import re
import sys

from .guest_init import GuestInitError, create_vsock_listener, serve_vsock_connection
from .guest_runtime import FixedProfileExecutor


def _identity_from_kernel_cmdline(raw: str) -> tuple[str, str]:
    values: dict[str, str] = {}
    for token in raw.split():
        if token.startswith("jarvis.attempt_id="):
            key, value = token.split("=", 1)
            if key in values:
                raise GuestInitError("Duplicate attempt identity in trusted kernel command line.")
            values[key] = value
        elif token.startswith("jarvis.workspace_digest="):
            key, value = token.split("=", 1)
            if key in values:
                raise GuestInitError("Duplicate workspace digest in trusted kernel command line.")
            values[key] = value
    attempt = values.get("jarvis.attempt_id", "")
    digest = values.get("jarvis.workspace_digest", "")
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,47}", attempt):
        raise GuestInitError("Trusted kernel command line has no valid attempt identity.")
    if not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise GuestInitError("Trusted kernel command line has no valid workspace digest.")
    return attempt, digest


def main() -> int:
    try:
        with open("/proc/cmdline", encoding="ascii") as stream:
            attempt_id, workspace_digest = _identity_from_kernel_cmdline(stream.read())
        listener = create_vsock_listener(port=1052, backlog=1)
        try:
            conn, _ = listener.accept()
            try:
                serve_vsock_connection(
                    conn,
                    expected_attempt_id=attempt_id,
                    expected_workspace_digest=workspace_digest,
                    executor=FixedProfileExecutor(),
                )
            finally:
                conn.close()
        finally:
            listener.close()
        return 0
    except (OSError, GuestInitError) as exc:
        # Preserve the concrete startup failure in the guest serial/journal log;
        # never silently turn a broken listener or confinement check into exit 1.
        print(f"jarvis-guest startup/RPC failed: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
