# JARVIS device bridge production rollout runbook

This is a **manual, approval-gated production procedure** for PR #94. It is not executed by CI. Do not deploy the Worker or apply the remote D1 migration until the repository owner explicitly approves the production change.

## Live preflight snapshot (2026-12-06)

Read-only inspection of the connected Cloudflare account found:

- Worker `jarvis-ai-gateway` exists.
- D1 database `jarvis-device-bridge` exists and matches the UUID in `wrangler.toml`.
- The Worker currently has the expected `DEVICE_DB`, `AI`, `BROWSER`, and `CHAT_LIMITER` bindings.
- At the time of this historical inspection, the secret *names* included `JARVIS_DEVICE_TOKEN`, `JARVIS_APP_TOKEN`, `JARVIS_AI_KEY`, `GEMINI_API_KEY`, `GROQ_API_KEY`, `OPENROUTER_API_KEY`, and `GROK_API_KEY`. Secret values were not read. OpenRouter is no longer used by the current Worker source; remove any obsolete provider secrets only after verifying no deployed Worker version still references them.
- The live database has `devices`, `task_events`, and `device_checkpoints`, but does **not** yet have `device_tasks`.
- The live database has four active device records. Two store legacy 16-character fingerprints and two store 64-character SHA-256 fingerprints. PR #94 requires a 64-character fingerprint, so the two legacy devices must be re-enrolled with the bootstrap token after the new Worker is deployed.
- The live database did not contain the Wrangler `d1_migrations` history table at inspection time. Its existing base tables match the idempotent `0001_init.sql` schema, but migration history must be reconciled before applying remote migrations.
- The separate `tasks` table is used by another task subsystem; it is not a substitute for `device_tasks`.

This snapshot is informational and can change. Repeat every preflight check immediately before rollout.

## Gate 0 — prerequisites

1. PR #94 must be reviewed, approved, and merged by the repository owner. Passing CI alone is not production approval.
2. Confirm the intended Cloudflare account and the `jarvis-ai-gateway` Worker before running any remote command.
3. Confirm the bootstrap credential configured as `JARVIS_DEVICE_TOKEN` is still available to the owner. Never paste it into GitHub, this document, ChatGPT, a shell command, or a task payload.
4. Ensure each existing Termux installation that must remain connected has its original config file available. The updated agent migrates the legacy `token` field locally to `bootstrap_token`, creates a unique random `device_token`, and removes the bootstrap credential only after the Worker confirms `auth_mode=device_scoped`.
5. Do not print or export token values or token hashes into logs, tickets, or chat.

## Gate 1 — backup and migration reconciliation

Run from the repository's `worker/` directory using an authenticated Wrangler session:

```sh
npx wrangler whoami
npx wrangler d1 info jarvis-device-bridge
mkdir -p "$HOME/jarvis-secure-backups"
chmod 700 "$HOME/jarvis-secure-backups"
npx wrangler d1 export jarvis-device-bridge --remote --output "$HOME/jarvis-secure-backups/jarvis-device-bridge-pre-pr94.sql"
chmod 600 "$HOME/jarvis-secure-backups/jarvis-device-bridge-pre-pr94.sql"
npx wrangler d1 migrations list jarvis-device-bridge --remote
```

The export contains device records and credential fingerprints. Keep it private and outside the repository.

Because the live database currently has no `d1_migrations` table, inspect the migration-list output before proceeding. The base migration `0001_init.sql` uses `CREATE TABLE IF NOT EXISTS` and `CREATE INDEX IF NOT EXISTS`; the live base schema was read-only checked against it. If Wrangler lists it as pending, confirm that the live schema still matches before allowing it to be recorded. If Wrangler reports drift, unexpected pending migrations, or a different database, **stop** and reconcile manually. Do not delete tables or reset the database.

Only after that review, apply the pending migration set interactively:

```sh
npx wrangler d1 migrations apply jarvis-device-bridge --remote
```

Review Wrangler's migration names at the confirmation prompt. The expected new schema change is `0002_device_tasks.sql`, which adds the allowlisted device task queue. Do not use `--yes` for this production step.

Verify the table and migration history:

```sh
npx wrangler d1 execute jarvis-device-bridge --remote --command "SELECT name FROM sqlite_master WHERE type='table' AND name IN ('devices','task_events','device_checkpoints','device_tasks','d1_migrations') ORDER BY name;"
npx wrangler d1 execute jarvis-device-bridge --remote --command "SELECT COUNT(*) AS device_task_rows FROM device_tasks;"
```

Expected: `device_tasks` exists; existing device rows are preserved; the queue starts empty unless pre-existing test data is found. Do not proceed if the result differs.

## Gate 2 — deploy the Worker

After PR #94 is merged and Gate 1 is verified, from `worker/`:

```sh
npm install --no-audit --no-fund
npm test
npm run typecheck
npx wrangler deploy
```

Do not change or rotate any Worker secret as part of this deployment. The secret names were present at preflight, but their values cannot be read back and were not validated. If a required secret is missing or invalid, stop and configure it securely through Wrangler's hidden prompt.

Verify the public health endpoint and the deployed Worker version. Health output must not contain secret values. Verify that the Worker can reach the D1 binding before attempting device enrollment.

## Gate 3 — controlled Termux enrollment

On the intended Android device, in Termux, from the checked-out repository root:

```sh
python scripts/jarvis_termux_agent.py --setup
python scripts/jarvis_termux_agent.py --once
```

- Enter the existing `JARVIS_DEVICE_TOKEN` bootstrap value only at the hidden prompt.
- Keep the generated device ID shown by setup; it is unique and must be used for the verification queries.
- Use the configured HTTPS gateway URL unless the owner has explicitly verified a different Worker URL.
- The first successful heartbeat must return `auth_mode=device_scoped`; the agent should then discard the bootstrap credential from its local config.
- Verify locally without printing secrets:

```sh
python -c "import json,pathlib; p=pathlib.Path.home()/'.config/jarvis-termux-agent/config.json'; d=json.loads(p.read_text()); print({'device_id':d.get('device_id'),'has_device_token':bool(d.get('device_token')),'bootstrap_token_retained':bool(d.get('bootstrap_token'))})"
```

Expected: a device ID is present, `has_device_token` is true, and `bootstrap_token_retained` is false.

Verify the D1 record without selecting the hash itself:

```sh
npx wrangler d1 execute jarvis-device-bridge --remote --command "SELECT device_id,name,length(token_hash) AS fingerprint_length,last_seen_at,revoked_at FROM devices WHERE device_id='DEVICE_ID';"
```

Expected: one active record for this device, `fingerprint_length=64`, and a recent `last_seen_at`.

Repeat enrollment one device at a time for any other existing Termux installation that must continue working. The two legacy 16-character records will not authenticate with PR #94 until re-enrolled.

## Gate 4 — harmless queue smoke test

Only after enrollment verification, insert one harmless diagnostics task for the exact device ID. Replace `DEVICE_ID` with the ID printed by setup (the accepted ID character set is alphanumeric, dot, underscore, and hyphen):

```sh
npx wrangler d1 execute jarvis-device-bridge --remote --command "INSERT INTO device_tasks (id,device_id,action,payload_json,status,created_at) SELECT lower(hex(randomblob(16))),'DEVICE_ID','termux_diagnostics','{}','queued',strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE EXISTS (SELECT 1 FROM devices WHERE device_id='DEVICE_ID' AND revoked_at IS NULL);"
python scripts/jarvis_termux_agent.py --once
npx wrangler d1 execute jarvis-device-bridge --remote --command "SELECT status,action,claimed_at,completed_at FROM device_tasks WHERE device_id='DEVICE_ID' ORDER BY created_at DESC LIMIT 1;"
```

Expected: the task transitions from `queued` to `claimed` to `completed`, and the agent reports a successful `task_finished` event. `termux_diagnostics` only reports tool availability and platform metadata; it does not modify project files. Do not queue `git_fetch`, `worker_tests`, or `gradle_debug_build` until the harmless diagnostics test succeeds.

## Rollback and stop conditions

- If the Worker deployment fails, leave the D1 migration in place and roll the Worker back to the previous known-good deployment using Cloudflare's deployment controls. The additive `device_tasks` table can remain unused.
- Do not drop `device_tasks` as an automatic rollback; preserve task/audit data for diagnosis.
- If enrollment returns 401/403, stop. Do not repeatedly retry or expose tokens. Check that the correct bootstrap secret is configured and that the device has not been revoked.
- If any existing device cannot be re-enrolled, stop before retiring its old configuration.
- If a device is lost, revoke its record by setting `revoked_at` for that exact `device_id`; never delete unrelated device records.
- No arbitrary shell, release, deployment, destructive filesystem, or phone-control task is allowed through this queue.

## Approval boundary

This document prepares the rollout only. Remote migration, Worker deployment, secret changes, and live task execution are production actions and require explicit owner approval at the time of execution.
