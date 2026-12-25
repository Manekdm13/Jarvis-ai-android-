# Firecracker dedicated-host runtime work

## Implemented and exercised in CI

- A strict Firecracker jailer launcher with a non-root guest UID/GID, delegated cgroup-v2 subtree, and named network namespace.
- A bounded Firecracker Unix-socket API client, VM configuration helpers, and a dedicated vsock UDS endpoint.
- Mutually authenticated TLS guest transport over Firecracker vsock. It pins peer-certificate fingerprints, uses bounded length-prefixed frames, binds requests to attempt/workspace identity, and has no TAP/TCP/plaintext fallback.
- A wall-clock watchdog, bounded guest output collection, and supervisor lifecycle state machine.
- A read-only teardown observer plus a separate Unix-socket observer service/client. The service checks peer UID credentials and signs nonce-bound evidence. The development default observer identity remains deliberately unqualified and is rejected by the supervisor. Production startup requires a provisioned `JARVIS_OBSERVER_ID` in `/etc/jarvis-observer/observer.env`; the systemd unit passes this exact identity into the evidence signer.
- A fixed-profile guest agent. It accepts only allowlisted command profiles; it does not accept shell text, executable paths, environment variables, or arbitrary command arguments.
- A pinned Android ES256 owner-public-key verifier (`owner_signature.py`) that validates exact public JWK fields, fingerprint-derived key IDs, canonical DER ECDSA signatures, root-owned mode-0400 key-pin files, and bounded OpenSSL verification. Its unit tests use generated test keys only; production pinning remains administrator-controlled.
- The pinned guest-image build recipe now creates the amd64 kernel, initramfs, ext4 rootfs, and SHA-256 manifest; installs the systemd guest service, Python guest package, Node.js 24.22.2, and fixed specialist test bundle prerequisites; and configures separate read-only workspace and credential drives plus a bounded writable output drive.
- The Firecracker GitHub Actions qualification workflow installs pinned build tools, builds that guest image, verifies its manifest and kernel configuration, downloads a checksum-pinned Firecracker release, boots the built image with KVM, provisions disposable per-attempt test certificates on a read-only credential disk, and executes the guest specialist smoke test over authenticated mTLS AF_VSOCK. This is real guest-boot and guest-agent evidence on an ephemeral GitHub-hosted runner.
- Unit/security suites cover the supervisor, host primitives, observer IPC, guest confinement, credential disks, mTLS transport, owner-approval binding, durable CID registry, output quarantine, and the evaluator → capability-growth → self-improvement hand-off.

These CI results do **not** prove that a persistent dedicated host is deployed or production-qualified. The ephemeral runner and its disposable certificates are test fixtures. No production source-code execution is enabled by passing GitHub Actions.

## Production host dependencies not yet provisioned

The authority-bearing production dependencies remain absent and must be administered outside this repository:

- A dedicated Linux host with KVM restricted to the JARVIS service, pinned Firecracker/jailer binaries, an administrator-created cgroup-v2 delegated subtree, private jail/staging filesystems, and deny-all network namespace/TAP policy.
- A root-only local Unix-domain host-control service entrypoint (`host_service.py`) and systemd unit. It requires a mode-0400 root-owned config, a SHA-256-pinned runtime factory beneath `/opt/jarvis-host`, a short-lived signed host qualification manifest bound to the host config, guest image and supervisor revision, and kernel-verified `SO_PEERCRED` peer UIDs. It accepts only the three fixed guest profiles and exact checked-out source revision. It has no TCP listener or Termux/ordinary-host fallback.
- The host systemd unit owns `/run/jarvis-host` as a mode-0700 `RuntimeDirectory`, uses `RuntimeDirectoryPreserve=no` and `KillMode=control-group`, and the runtime factory MUST set `FirecrackerHostBackend.staging_root` to a dedicated child such as `/run/jarvis-host/staging`. The staged workspace and all guest disk images—including the ext4 image containing the guest private key—therefore live on volatile `/run` storage. On service stop/restart, systemd kills the complete service cgroup before removing the runtime directory, so crash-leftover credential images are not retained on persistent `/srv` or `/var/lib` storage. Keep durable attempt/revocation ledgers and source workspaces outside this volatile directory.
- The pinned runtime factory is deliberately administrator-supplied and is not yet present in this repository or deployed. It must instantiate the same durable attempt ledger, `LedgerBoundBackend`, Firecracker backend, per-attempt TLS issuer/revoker, separately credentialed observer client, pinned owner verifier, receipt signer/verifier, quarantine store and workspace request builder. Without this external module and production keys, the host service refuses to start.
- The same root-owned SQLite `AttemptLedger` must be passed to `PerAttemptGuestTLSAuthority` as its revocation journal and to `LedgerBoundBackend`. Before contacting the CA, the authority transactionally records an `issuing` intent bound to the attempt/workspace. The production issuer MUST be idempotent by `attempt_id` and return the exact same certificate/key pair when queried after a lost response. Because the host never persists the guest private key in SQLite, the issuer must retain recoverable key material only in a dedicated KMS/HSM-backed encrypted escrow or equivalent protected CA custody, enforce attempt/workspace binding and access audit, and erase the escrow after verified revocation/retention expiry; startup re-queries this intent and persists only the public guest certificate. The journal stores no guest private key. It transitions to `revoking` and is retained until the trusted CA revoker succeeds. `FirecrackerHostBackend` reconciles both `issuing` and `revoking` records before accepting work and refuses to start if the journal is corrupt, the issuer cannot recover an intent, or the CA cannot confirm revocation. The production revoker must be idempotent for the exact `(attempt_id, certificate)` pair to tolerate a lost response after a successful CA operation.
- A long-lived host service that instantiates the concrete `FirecrackerHostBackend`, wires it through `AttemptSupervisor` and `LedgerBoundBackend`, and is the only service allowed to claim attempts and launch guests.
- Production pinned owner-key configuration and runtime-factory wiring. The Android ES256 verifier implementation (`owner_signature.py`) is now present and unit-tested; the host still needs an administrator-pinned public JWK in a root-owned mode-0400 config and a production runtime factory that passes `PinnedP256OwnerVerifier` into `verify_owner_approval`. Test keys and test signature verifiers are not production owner identity.
- A production per-attempt guest certificate issuer, host trust roots, protected key custody, rotation, and revocation. CI uses disposable certificates and must not be mistaken for production credential custody.
- A separately credentialed independent observer with an administrator-qualified UID, protected Ed25519 signing key, pinned verifier identity, and independently validated process/cgroup/namespace/TAP/mount/jail observations. Production deployment must provide `/etc/jarvis-observer/observer.env` with a non-placeholder `JARVIS_OBSERVER_ID`, protected from untrusted modification, and bind that exact identity into the host qualification manifest. The development default remains `host-observer-unqualified`, which the supervisor rejects.
- Durable production attempt fencing/claim ledger, receipt signer and pinned receipt verifier, durable output quarantine, and restart/replay recovery tests.
- Dedicated-host integration evidence for deny-all egress, resource limits, timeout and forced termination, supervisor crash/restart, complete teardown, observer independence, and quarantine/re-run behavior.

## Required production qualification sequence

1. Provision the dedicated host and service identities as an administrator. Do not run the host service as an ordinary application or Termux process.
2. Install the exact pinned Firecracker/jailer binaries and build the immutable guest image in a disposable, restricted image-builder. Independently verify kernel, initramfs, rootfs, Node runtime, service unit, and manifest digests before promotion to the host.
3. Configure the host-owned cgroup, jail, namespace, TAP and nftables policy. Independently read back every limit and deny-all rule before allowing a guest launch.
4. Provision production-only owner verification, per-attempt mTLS issuance/revocation, observer signing/verification, attempt fencing, receipt signing/verification, and output quarantine. Keep all private keys outside the guest, repository, Termux device, and model context.
5. Run the real guest-boot and mTLS specialist qualification on that dedicated host using production-issued one-attempt credentials. Verify UID/GID, seccomp, no-new-privileges, zero capabilities, read-only workspace and credential mounts, bounded writable output, timeouts, process termination, network isolation, and full teardown.
6. Independently qualify the observer against the exact VM PID/start time, cgroup membership, namespace inode, TAP ifindex, mountinfo, jail root, and process tree. Verify nonce/replay resistance and protected key custody.
7. Exercise the production workspace request builder and supervisor with owner-signed exact-snapshot approvals. Verify that output is released only after the pinned signed receipt and independent teardown attestation pass.
8. Wire the resulting qualified host adapter as the real executor for the three-engine orchestrator. Only then may the trusted host authority promote a mission from `WAITING_FOR_DEDICATED_HOST` to `DEDICATED_HOST_QUALIFIED`, and that promotion must be bound to the authenticated host qualification—not a model-generated flag, CI result, or client assertion.
9. Run adversarial crash, timeout, resource-exhaustion, invalid-certificate, replay, tampered-output, incomplete-teardown, and clean-retry tests. Preserve failed attempts in quarantine.

10. Install the observer and host-control systemd units only after provisioning their protected configuration. The observer environment file must set a non-placeholder, administrator-qualified observer ID that matches the signed host qualification manifest. Keep the root-only host service config mode 0400 and its digest-pinned runtime factory under `/opt/jarvis-host`. Verify service identities, Unix-socket peer UID allowlist, and qualification expiry/revalidation before allowing any caller to connect.

## Outbound host broker (transport implementation; production disabled)

The outbound broker is a separate, unprivileged systemd service. It polls the existing
HTTPS device-task API using a host-specific device identity and bearer credential,
renews the task lease while an attempt is running, and forwards only the
`firecracker_execution` action to the root-owned host service over its private
Unix socket. It rejects arbitrary shell commands, unknown payload fields,
unsupported profile/check pairs, stale revisions, and unverified/mismatched
host receipts. Guest stdout is not copied into the queue database; only a bounded
receipt-bound summary is reported.

### Broker provisioning prerequisites

1. Provision a distinct Worker device identity for the dedicated host (do not reuse
   the Redmi/Termux device identity). Enrol it through the existing administrator
   bootstrap flow with a unique random device token. The Worker stores only its
   token fingerprint. Keep the raw token in the host's protected broker config.
2. Create `/etc/jarvis-host/broker.json` as root-owned, group-readable only by
   `jarvis-host`, mode `0440`. It must contain exactly:
   `schema_version`, `gateway_url` (HTTPS origin), `device_id`,
   `device_token`, `socket_path`, and `poll_interval_seconds`.
   Never commit real credentials or paste them into ChatGPT. The broker `device_id` must exactly equal the host service qualification `host_id`; the broker rejects any receipt from a different host identity.
3. Create the `jarvis-broker` service account and add it only to the
   `jarvis-host` socket group. Add its numeric UID to the root-owned
   `allowed_peer_uids` list in the host service config. Keep the host service
   socket group and broker identity separate from guest and observer identities.
4. Install `jarvis-firecracker-broker.service` alongside the host and observer
   units. It has outbound HTTPS plus Unix-socket access only; it has no guest
   device access, KVM access, shell interface, or permission to modify the host
   runtime configuration.
5. Queue a `firecracker_execution` task to the dedicated host's device ID only
   after a real owner-signed mission envelope has been prepared. Android now has a
   separate paired-host identity and a guarded signed-dispatch adapter; the adapter
   first checks the Worker readiness gate and then validates the exact per-attempt
   owner approval. It is not yet driven by a complete trusted attempt-snapshot
   provider or canonical mission/result synchronizer, so it is not yet a production
   mission dispatch path.

### Broker acceptance and remaining integration

- Unit tests cover HTTPS-only gateway configuration, strict task/action/profile
  validation, bounded result handling, no guest-output persistence, and rejection
  of a receipt that does not bind the request, host, mission, and exact source SHA.
- The existing Worker device-task claim/renew/result endpoints provide the
  10-minute lease and stale-claim rejection. The broker renews every 120 seconds
  during host execution and does not publish a result after losing its lease.
- The broker forwards the owner's approval envelope unchanged. The independently
  provisioned runtime factory must still verify the owner signature and exact
  mission/task/profile binding before the supervisor launches a guest.
- This transport code and its CI tests do not provision the dedicated host,
  create production credentials, qualify the host, or enable execution. The Android
  paired-host dispatch adapter now supports the signed queue hand-off, but a trusted
  attempt-snapshot provider and canonical D1/Workflow result synchronization are
  still missing. No main-chat command may dispatch a guest until those services are
  integrated and independently qualified.


## Production deployment gate

The manual Worker deployment workflow is fail-closed until the dedicated host is independently qualified and its identity is paired:

- Set the repository Actions variable `JARVIS_FIRECRACKER_HOST_DEVICE_ID` to the dedicated host's exact enrolled device ID.
- Set `JARVIS_FIRECRACKER_HOST_QUALIFIED=true` only after the host, runtime factory, observer, immutable image, owner-key pinning, teardown, and receipt-binding acceptance tests have all passed on the actual production host.
- The workflow checks that the configured host ID has an active Worker device record, a non-empty device-token hash, an active paired P-256 app key, and a broker heartbeat within the last five minutes before applying D1 migrations or deploying the Worker.
- The GitHub-hosted KVM smoke test is necessary but does not qualify a production host. Never set the qualification variable based only on CI.

## Paired Android readiness and dispatch preflight

The paired-device API now exposes `POST /v1/missions/host/status`. It requires the
Android installation's paired P-256 request signature and reports a dispatch
readiness snapshot only when all of these conditions hold:

- The administrator-controlled `JARVIS_FIRECRACKER_HOST_QUALIFIED` value is
  exactly `true`.
- `JARVIS_FIRECRACKER_HOST_DEVICE_ID` is a valid configured device identity.
- The matching Worker device is active, has a non-empty token hash, and has an
  active paired P-256 app key.
- The broker has refreshed `devices.last_seen_at` within the previous five
  minutes. An authenticated idle `/v1/device/tasks/next` poll now refreshes this
  heartbeat as well as the existing claim/renew operations.

The manual deploy workflow passes those same checked GitHub Actions variables
into the Worker through Wrangler `--var` arguments. This prevents the deploy
preflight from passing while the runtime endpoint silently sees an empty host
configuration. In the Android app, `host status` displays this readiness result.

`dispatchDedicatedHost` no longer trusts a locally stored
`DEDICATED_HOST_QUALIFIED` enum. It accepts only a persisted, owner-approved,
unexpired mission that is still waiting for the host gate, confirms the server
readiness result refers to the exact paired host ID, validates the bounded
per-attempt approval envelope, and then signs the Worker queue request with the
host-specific Android Keystore identity. Local mission state is never promoted
by this check.

This endpoint is **not** a host attestation and does not authorize execution:
`executionEnabled` remains false. The root-owned host service still independently
verifies its signed qualification manifest, pinned owner key, exact source
revision, workspace digest, fencing token, resource limits, and detached
per-attempt owner signature before a guest may start.

The remaining phone-to-host integration blockers are a trusted source of the
fresh attempt snapshot (attempt/task IDs, exact workspace digest, fencing token,
fixed profile/check, resource limits and network policy) and a verifier-backed
canonical D1/Workflow hand-off for host claim, result, receipt and completion.
Until those are connected, the Android readiness command is diagnostic and the
signed dispatch helper is not presented as an end-to-end user workflow.

## Safety gate

Until every production dependency and dedicated-host acceptance test above is complete, the runtime must remain disabled. A green GitHub-hosted KVM run qualifies the immutable guest and mTLS test path only; fake backends qualify orchestration logic only. Neither qualifies a persistent production host.

Do not fall back to Termux, ordinary subprocess execution, containers, an unconfined host process, or the GitHub-hosted CI runner for live repository source-code execution. Missing trust, credentials, host health, or teardown evidence must leave the approved mission waiting or blocked without silently changing its execution target.
