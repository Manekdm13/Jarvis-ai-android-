# JARVIS Termux companion agent

This agent is an outbound-only companion for a user's own Termux checkout. It does not expose SSH, listen on a network port, or accept arbitrary shell commands.

## Supported tasks

The agent first polls the authenticated Cloudflare D1 device-task queue. If the deployed Worker does not yet expose that route (HTTP 404), it falls back to polling this public repository for issues created by `Manekdm13` whose title starts with `[JARVIS TASK]`. Task issue titles and JSON bodies are public because this repository is public; never put secrets, personal information, or private command output in a task. Queue and issue tasks accept one fixed `action` value:

- `termux_diagnostics`
- `git_status`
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

Paste the device-specific credential only into the hidden prompt. It is stored in `~/.config/jarvis-termux-agent/config.json` with restrictive file permissions. Do not use the admin/enrollment token as the agent credential.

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

## Device enrollment and security

Each device must have its own random credential (at least 32 characters). An administrator provisions it once using the separate `JARVIS_DEVICE_TOKEN` secret; the agent then uses only its device credential. Example enrollment request (replace placeholders locally; never commit real tokens):

```sh
curl -X POST "$GATEWAY/v1/device/enroll" \
  -H "Authorization: Bearer $JARVIS_DEVICE_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"device_id":"redmi-termux","name":"Redmi Note 13","device_token":"REPLACE_WITH_A_UNIQUE_RANDOM_DEVICE_SECRET"}'
```

The agent's hidden setup prompt must receive the exact `device_token` value used for that device's enrollment. Task enqueue and enrollment require the admin token; heartbeat, events, status, task claiming, and task results require the matching device credential. D1 stores a full SHA-256 fingerprint, not the raw device credential. Re-enroll a device to rotate its credential; revoked devices are rejected.

- The agent only makes outbound HTTPS requests.
- The device credential is entered through a hidden prompt and is never printed.
- Task issuer is checked against the repository owner.
- Actions are a fixed allowlist; no arbitrary shell is evaluated.
- Build/test output is truncated and basic credential patterns are redacted.
- Keep the token private. Revoke/rotate it if the phone is lost.
