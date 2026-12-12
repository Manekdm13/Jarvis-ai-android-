# JARVIS Termux companion agent

This agent is an outbound-only companion for a user's own Termux checkout. It does not expose SSH, listen on a network port, or accept arbitrary shell commands.

## Supported tasks

The agent first polls the authenticated Cloudflare D1 device-task queue. If the deployed Worker does not yet expose that route (HTTP 404), it falls back to polling this public repository for issues created by `Manekdm13` whose title starts with `[JARVIS TASK]`. Task issue titles and JSON bodies are public because this repository is public; never put secrets, personal information, or private command output in a task. Queue and issue tasks accept one fixed `action` value:

- `termux_diagnostics`
- `git_status`
- `repo_inspect` (read-only Git metadata and tracked-path inventory)
- `repo_read_file` (read-only, bounded inspection of one tracked source file)
- `git_fetch`
- `worker_tests`
- `gradle_debug_build`

No shell command, arguments, script text, release, push, delete, credential, or phone-control action is accepted from issue content. The worker records heartbeats and task results in the isolated `jarvis-device-bridge` D1 database.

## Install on Termux

Install Python and Node.js (for Worker tests):

```sh
pkg install python nodejs-lts -y
```

From the repository root:

```sh
python scripts/jarvis_termux_agent.py --setup
```

Paste the one-time bootstrap token only into the hidden prompt. The agent generates a separate random credential for this device and stores both credentials in `~/.config/jarvis-termux-agent/config.json` with restrictive file permissions. Once the Worker confirms device-scoped authentication, the bootstrap token is discarded from the local config. Older Workers are detected by the missing authentication-mode response and temporarily retain the bootstrap credential for compatibility.

Start a one-time connection test:

```sh
python scripts/jarvis_termux_agent.py --once
```

Then start continuous polling:

```sh
termux-wake-lock
python scripts/jarvis_termux_agent.py
```

Keep Termux running and exempt it from Android battery optimization for reliable background polling. Android may still stop background processes under memory pressure.


## Start automatically after Android reboot (Termux:Boot)

This optional startup path does not install apps or change Android settings automatically.

1. Install the Termux:Boot add-on from the same trusted source and signing family as Termux. Open Termux:Boot once.
2. Keep the checkout at `$HOME/Jarvis-ai-android-`, or set `JARVIS_PROJECT_DIR` in the launcher for another path.
3. From the repository root, install the launcher:

   ```sh
   mkdir -p ~/.termux/boot
   cp termux/boot/10-jarvis-agent ~/.termux/boot/10-jarvis-agent
   chmod 700 ~/.termux/boot/10-jarvis-agent
   ```

4. Run it once manually and inspect `~/.local/state/jarvis-termux-agent/logs/boot-agent.log`.
5. In Android/HyperOS settings, allow Termux and Termux:Boot autostart where available, set battery use to unrestricted/no restrictions, and allow background activity. Menu names vary by version.
6. Reboot and inspect the log and agent heartbeat/task status. Keep manual startup available as a recovery method.

The launcher checks for an existing PID/process, uses an atomic startup lock, acquires a Termux wake lock when available, and stores output in a persistent log. It starts a bounded supervisor for the fixed Python companion agent. If the agent exits unexpectedly, the supervisor retries with exponential backoff (15 seconds up to 5 minutes), allows at most five consecutive restarts, and resets the retry budget after a stable 15-minute session. A local stop signal shuts down the child without restarting it. Invalid retry settings fail closed. CI tests exercise the supervisor with stub processes and **do not prove physical-device boot behavior**. Android/HyperOS may still stop background work. Redmi Note 13 4G reboot and crash-recovery acceptance remains a device test. The authenticated D1 task queue grants a 10-minute claim lease; while a task runs, the agent renews that claim every two minutes using its device credential and current claim token. If the process dies, the boot supervisor can restart the agent immediately, but the in-flight task remains leased until the 10-minute timeout; the next poll can then reclaim it with a fresh claim token. A replaced claim token prevents the old process from submitting a late result, and the Worker also rejects completion once the 10-minute lease has expired—even before another poll reclaims the task. This is at-least-once task delivery: actions that make changes must use durable mission checkpoints or otherwise be idempotent, because a crash after an external side effect but before result acknowledgement can cause a retry.
 
## Task format

A task issue created by the repository owner uses a title such as `[JARVIS TASK] Check Termux toolchain` and a JSON body such as:

```json
{"action":"termux_diagnostics"}
```

The agent registers and reports events through the authenticated `/v1/device/*` API, with legacy `/bridge/*` fallback for heartbeat and event reporting. It claims queued work from `/v1/device/tasks/next` and posts a bounded completion result to `/v1/device/tasks/result`; the Worker accepts completion only for a task currently claimed by that device. ChatGPT can enqueue allowlisted work through the authenticated device-task endpoint and inspect D1 task/audit records. GitHub Issues remain a compatibility fallback while the Worker deployment is being updated. This is an outbound polling bridge, not a raw SSH session.

## Security

- The agent only makes outbound HTTPS requests.
- The one-time bootstrap token is entered through a hidden prompt and is never printed.
- Each enrolled device has a separate random credential; only its SHA-256 digest is stored in D1.
- Device events, queue claims, results, and status reads require the credential registered to that exact device ID; revoked devices are rejected.
- The bootstrap token is reserved for enrollment and trusted task enqueueing, not device polling or result reporting.
- Task issuer is checked against the repository owner.
- Actions are a fixed allowlist; no arbitrary shell is evaluated.
- `repo_inspect` reads only Git metadata and tracked path names; it does not read file contents, ignored files, or secrets and does not modify the working tree.
- `repo_read_file` accepts only repository-relative tracked paths, blocks credential/config/key files and generated directories, rejects symlink escapes, and caps reads at 32 KiB. It does not modify the working tree.
- Build/test output is truncated and basic credential patterns are redacted.
- Keep the token private. Revoke/rotate it if the phone is lost.
