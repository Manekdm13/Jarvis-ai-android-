"""Wall-clock watchdog for a single jailed Firecracker process."""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Callable

from .jailer import JailedVM, JailerProcess


@dataclass(frozen=True)
class WatchdogResult:
    timed_out: bool
    elapsed_seconds: float
    process_exited: bool


class VMWatchdog:
    """Terminate the jailer process group when the approved wall clock expires.

    A watchdog timeout is a stop request, not teardown attestation. The caller
    must still invoke the independent host observer and quarantine on ambiguity.
    """

    def __init__(self, *, monotonic: Callable[[], float] = time.monotonic,
                 stop: Callable = JailerProcess.stop,
                 sleep: Callable[[float], None] = time.sleep):
        self._monotonic = monotonic
        self._stop = stop
        self._sleep = sleep

    def wait(self, vm: JailedVM, timeout_seconds: int,
             poll_interval: float = 0.05) -> WatchdogResult:
        if (isinstance(timeout_seconds, bool) or not isinstance(timeout_seconds, int)
                or not 1 <= timeout_seconds <= 3600):
            raise ValueError("Watchdog timeout must be an integer from 1 to 3600 seconds.")
        if not 0.001 <= poll_interval <= 1:
            raise ValueError("Watchdog poll interval is outside its hard bounds.")
        started = self._monotonic()
        deadline = started + timeout_seconds
        while self._monotonic() < deadline:
            if vm.process.poll() is not None:
                return WatchdogResult(False, self._monotonic() - started, True)
            self._sleep(poll_interval)
        self._stop(vm)
        return WatchdogResult(True, self._monotonic() - started, vm.process.poll() is not None)
