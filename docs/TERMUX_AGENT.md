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

No shell command, arguments, script text, release, push, delete, credential, or phone-control action is accepted from issue content. The worker records heartbeats and task results in the isolated `jarvis-device-bridge` D1 database. Self-improvement workspace tasks use the fixed operations `inspect`, `apply`, `validate`, `autonomous`, `plan_specialists`, `execute_next_task`, and `publish_draft_pr`; `execute_next_task` is pinned to the enrolled checkout's full Git HEAD SHA before it is queued, and the Worker rejects missing or malformed revisions.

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
