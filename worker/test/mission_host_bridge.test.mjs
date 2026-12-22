import test from "node:test";
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import {
  buildPinnedMissionAttemptSnapshot,
  verifyPinnedMissionHostResult,
  persistMissionAttemptSnapshot,
  loadPersistedMissionAttemptSnapshot,
  recordVerifiedMissionHostResult,
  MissionHostBridgeError,
} from "../src/mission_host_bridge.ts";

const now = 1_800_000_000_000;
const mission = {
  mission_id: "mission-bridge-001", owner_device_id: "redmi-owner",
  state: "dispatching", revision: 7, contract_sha256: "a".repeat(64),
  allowed_paths_json: JSON.stringify(["worker/src", "worker/test"]),
  resource_limits_json: JSON.stringify({
    max_attempts: 2, max_wall_seconds: 60, max_parallel_tasks: 1,
    max_output_bytes: 1024 * 1024,
  }),
};
const task = {
  task_id: "task-bridge-001", specialist_id: "coding.specialist",
  postcondition: "The targeted tests pass and the patch is reviewed.",
  risk: "medium", state: "assigned",
};
const approval = {
  schema_version: 1, mission_id: mission.mission_id, task_id: task.task_id,
  attempt_id: "attempt-bridge-001", owner_id: "faizan-owner",
  signing_key_id: "owner-key-01", issued_at_ms: now - 1000, expires_at_ms: now + 60_000,
  workspace_digest: "c".repeat(64), command_profile: "python-tests",
  allowed_paths: ["worker/src", "worker/test"],
  resource_limits: {
    cpu_millis: 1000, memory_bytes: 512 * 1024 * 1024, disk_bytes: 1024 ** 3,
    pids: 64, wall_clock_ms: 60_000, output_bytes: 1024 * 1024,
  },
  network_policy: "deny_all", fencing_token: "d".repeat(64), signature: "owner-signature",
};
const attempt = {
  attempt_id: approval.attempt_id, dispatch_id: "dispatch-bridge-001",
  fencing_token: approval.fencing_token, lease_expires_at_ms: now + 120_000,
  base_revision: "b".repeat(40), workspace_sha256: approval.workspace_digest,
  command_profile: "python-tests", checks: ["python_tests"],
  host_identity: "jarvis-host-01", guest_image_sha256: "e".repeat(64),
};
async function snapshot(overrides = {}) {
  return buildPinnedMissionAttemptSnapshot({
    mission, task, attempt: { ...attempt, ...(overrides.attempt || {}) },
    ownerApproval: { ...approval, ...(overrides.approval || {}) },
    verifyOwnerApproval: async () => overrides.ownerVerified !== false,
    nowMs: now,
  });
}

test("builds a canonical snapshot only after exact owner approval verification", async () => {
  const result = await snapshot();
  assert.equal(result.snapshot.mission_revision, 7);
  assert.equal(result.snapshot.task_id, task.task_id);
  assert.equal(result.snapshot.owner_approval_sha256, "e5c0ff8060b91e1a19618e48fbce0789d5cd36b1db03015868c24d293cbb021b");
  assert.equal(result.snapshotSha256.length, 64);
  assert.equal(JSON.parse(result.snapshotJson).attempt_id, attempt.attempt_id);
});

test("rejects attempt leases shorter than the signed execution budget", async () => {
  await assert.rejects(snapshot({ attempt: { lease_expires_at_ms: now + 59_999 } }), /attempt lease/);
  await assert.rejects(snapshot({ attempt: { lease_expires_at_ms: now + 361_000 } }), /attempt lease/);
});

test("approval scope digest matches host canonicalization and excludes signature and workspace digest", async () => {
  const original = await snapshot();
  const changedSignature = await snapshot({ approval: { signature: "another-valid-signature" } });
  const changedWorkspace = await snapshot({
    approval: { workspace_digest: "9".repeat(64) },
    attempt: { workspace_sha256: "9".repeat(64) },
  });
  assert.equal(original.snapshot.owner_approval_sha256, changedSignature.snapshot.owner_approval_sha256);
  assert.equal(original.snapshot.owner_approval_sha256, changedWorkspace.snapshot.owner_approval_sha256);
  assert.notEqual(original.snapshotSha256, changedSignature.snapshotSha256);
  assert.notEqual(original.snapshotSha256, changedWorkspace.snapshotSha256);
});

test("rejects approval paths, network policy and OS limits outside the canonical mission", async () => {
  await assert.rejects(snapshot({ approval: { allowed_paths: ["../secrets"] } }), /unsafe path/);
  await assert.rejects(snapshot({ approval: { allowed_paths: ["docs"] } }), /exceeds the immutable canonical mission paths/);
  await assert.rejects(snapshot({ approval: { allowed_paths: ["worker/src", "WORKER/SRC"] } }), /case-colliding/);
  await assert.rejects(snapshot({ approval: { allowed_paths: ["C:/private"] } }), /unsafe path/);
  await assert.rejects(snapshot({ approval: { allowed_paths: ["worker\\\\src"] } }), /unsafe path/);
  await assert.rejects(snapshot({ approval: { allowed_paths: ["worker/src/credentials.json"] } }), /protected credential/);
  await assert.rejects(snapshot({ approval: { allowed_paths: ["worker/src/service-account.json"] } }), /protected credential/);
  await assert.rejects(snapshot({ approval: { allowed_paths: ["worker/src/firebase-adminsdk-prod.json"] } }), /protected credential/);
  await assert.rejects(snapshot({ approval: { allowed_paths: ["worker/src/gradle.properties"] } }), /protected credential/);
  await assert.rejects(snapshot({ approval: { network_policy: "allow_all" } }), /network policy/);
  await assert.rejects(snapshot({ approval: { resource_limits: {
    ...approval.resource_limits, wall_clock_ms: 60_001,
  } } }), /mission budgets/);
  await assert.rejects(snapshot({ approval: { resource_limits: {
    ...approval.resource_limits, output_bytes: 1_048_577,
  } } }), /mission budgets/);
});

test("rejects stale, mismatched, unsupported, and unverified owner approvals", async () => {
  await assert.rejects(snapshot({ ownerVerified: false }), MissionHostBridgeError);
  await assert.rejects(snapshot({ approval: { task_id: "another-task" } }), /does not bind/);
  await assert.rejects(snapshot({ approval: { expires_at_ms: now } }), /expired/);
  await assert.rejects(snapshot({ attempt: { command_profile: "shell" } }), /fixed allowlisted check/);
});

test("accepts a host result only when the receipt binds the exact pinned attempt", async () => {
  const pinned = await snapshot();
  const receipt = {
    schema_version: 1, attempt_id: attempt.attempt_id, task_id: task.task_id,
    approval_scope_digest: pinned.snapshot.owner_approval_sha256,
    workspace_digest: attempt.workspace_sha256, fencing_token: attempt.fencing_token,
    sandbox_id: "sandbox-001", exit_code: 0,
    started_at_ms: now - 5000, finished_at_ms: now - 1000,
    output_bytes: Buffer.byteLength("all tests passed"), output_digest: createHash("sha256").update("all tests passed").digest("hex"),
    network_policy: "deny_all", secrets_exposed: false,
    enforced_limits: pinned.snapshot.resource_limits,
    resource_enforcement: { cpu: true, memory: true, disk: true, pids: true, wall_clock: true, output: true },
    checks: { python_tests: "passed" },
    teardown: { confirmed: true, vm_destroyed: true, cgroup_empty: true,
      process_tree_empty: true, remaining_processes: 0, observer_id: "observer-01" },
    signing_key_id: "host-receipt-key", signature: "signed",
  };
  const response = {
    ok: true, status: "verified", request_id: attempt.dispatch_id,
    attempt_id: attempt.attempt_id, mission_id: mission.mission_id,
    host_id: attempt.host_identity, base_revision: attempt.base_revision,
    revision: attempt.base_revision, workspace_digest: attempt.workspace_sha256,
    checks: attempt.checks, results: [{ profile: "python-tests", check: "python_tests", exit_code: 0, output: "all tests passed" }],
    receipt,
  };
  const verified = await verifyPinnedMissionHostResult({
    response, snapshot: pinned.snapshot, snapshotSha256: pinned.snapshotSha256,
    verifyReceipt: async () => true,
  });
  assert.equal(verified.accepted, true);
  assert.equal(verified.attemptId, attempt.attempt_id);
  assert.equal(verified.receiptSha256.length, 64);
  assert.equal(verified.resultSha256.length, 64);

  await assert.rejects(verifyPinnedMissionHostResult({
    response: { ...response, host_id: "attacker-host" },
    snapshot: pinned.snapshot, snapshotSha256: pinned.snapshotSha256,
    verifyReceipt: async () => true,
  }), /exact pinned attempt snapshot/);
  await assert.rejects(verifyPinnedMissionHostResult({
    response: { ...response, receipt: { ...receipt, teardown: { ...receipt.teardown, vm_destroyed: false } } },
    snapshot: pinned.snapshot, snapshotSha256: pinned.snapshotSha256,
    verifyReceipt: async () => true,
  }), /did not confirm complete VM and process teardown/);
  await assert.rejects(verifyPinnedMissionHostResult({
    response, snapshot: pinned.snapshot, snapshotSha256: pinned.snapshotSha256,
    verifyReceipt: async () => false,
  }), /signature is invalid/);

  await assert.rejects(verifyPinnedMissionHostResult({
    response: { ...response, receipt: { ...receipt, output_bytes: receipt.output_bytes + 1 } },
    snapshot: pinned.snapshot, snapshotSha256: pinned.snapshotSha256,
    verifyReceipt: async () => true,
  }), /output byte count or digest/);
  await assert.rejects(verifyPinnedMissionHostResult({
    response: {
      ...response,
      results: [{ ...response.results[0], output: "tampered output" }],
    },
    snapshot: pinned.snapshot, snapshotSha256: pinned.snapshotSha256,
    verifyReceipt: async () => true,
  }), /output byte count or digest/);
});

test("rejects snapshot tampering before receipt verification", async () => {
  const pinned = await snapshot();
  await assert.rejects(verifyPinnedMissionHostResult({
    response: {}, snapshot: { ...pinned.snapshot, task_id: "tampered" },
    snapshotSha256: pinned.snapshotSha256, verifyReceipt: async () => true,
  }), /exact pinned attempt snapshot/);
});


function bridgeDb({ snapshotRow = null, missionRow = { state: "running", revision: 8 }, batchChanges = [1, 1, 1, 1] } = {}) {
  const batches = [];
  return {
    batches,
    prepare(sql) {
      let values = [];
      return {
        bind(...args) { values = args; return this; },
        async first() {
          if (sql.includes("SELECT a.attempt_snapshot_json")) return snapshotRow;
          if (sql.includes("SELECT state, revision FROM jarvis_missions")) return missionRow;
          return null;
        },
        async run() { return { success: true, meta: { changes: 1 } }; },
        sql,
        values: () => values,
      };
    },
    async batch(statements) {
      batches.push(statements);
      return batchChanges.map(changes => ({ success: true, meta: { changes } }));
    },
  };
}

async function verifiedFixture() {
  const pinned = await snapshot();
  const receipt = {
    schema_version: 1, attempt_id: attempt.attempt_id, task_id: task.task_id,
    approval_scope_digest: pinned.snapshot.owner_approval_sha256,
    workspace_digest: attempt.workspace_sha256, fencing_token: attempt.fencing_token,
    sandbox_id: "sandbox-001", exit_code: 0,
    started_at_ms: now - 5000, finished_at_ms: now - 1000,
    output_bytes: Buffer.byteLength("all tests passed"), output_digest: createHash("sha256").update("all tests passed").digest("hex"),
    network_policy: "deny_all", secrets_exposed: false,
    enforced_limits: pinned.snapshot.resource_limits,
    resource_enforcement: { cpu: true, memory: true, disk: true, pids: true, wall_clock: true, output: true },
    checks: { python_tests: "passed" },
    teardown: { confirmed: true, vm_destroyed: true, cgroup_empty: true,
      process_tree_empty: true, remaining_processes: 0, observer_id: "observer-01" },
    signing_key_id: "host-receipt-key", signature: "signed",
  };
  const response = {
    ok: true, status: "verified", request_id: attempt.dispatch_id,
    attempt_id: attempt.attempt_id, mission_id: mission.mission_id,
    host_id: attempt.host_identity, base_revision: attempt.base_revision,
    revision: attempt.base_revision, workspace_digest: attempt.workspace_sha256,
    checks: attempt.checks,
    results: [{ profile: "python-tests", check: "python_tests", exit_code: 0, output: "all tests passed" }],
    receipt,
  };
  const verified = await verifyPinnedMissionHostResult({
    response, snapshot: pinned.snapshot, snapshotSha256: pinned.snapshotSha256,
    verifyReceipt: async () => true,
  });
  return { pinned, response, verified };
}

test("persists and owner-scoped reads back the exact immutable attempt snapshot", async () => {
  const pinned = await snapshot();
  let persistedRow = null;
  const db = {
    prepare(sql) {
      let values = [];
      return {
        bind(...args) { values = args; return this; },
        async run() {
          assert.match(sql, /attempt_snapshot_sha256/);
          assert.equal(values[0], mission.owner_device_id);
          assert.equal(values[10], pinned.snapshotSha256);
          persistedRow = { attempt_snapshot_json: values[9], attempt_snapshot_sha256: values[10] };
          return { success: true, meta: { changes: 1 } };
        },
        async first() { return persistedRow; },
      };
    },
    async batch() { throw new Error("Snapshot persistence must use one conditional update."); },
  };
  await persistMissionAttemptSnapshot(db, {
    missionId: mission.mission_id, ownerDeviceId: mission.owner_device_id,
    attemptId: attempt.attempt_id, ...pinned,
  });
  const loaded = await loadPersistedMissionAttemptSnapshot(db, mission.mission_id, mission.owner_device_id, attempt.attempt_id);
  assert.equal(loaded.snapshotSha256, pinned.snapshotSha256);
  assert.deepEqual(loaded.snapshot, pinned.snapshot);
});

test("rejects tampered or absent persisted snapshots before canonical result synchronization", async () => {
  const { pinned, response } = await verifiedFixture();
  const badDb = bridgeDb({ snapshotRow: {
    attempt_snapshot_json: JSON.stringify({ ...pinned.snapshot, task_id: "tampered" }),
    attempt_snapshot_sha256: pinned.snapshotSha256,
  } });
  await assert.rejects(loadPersistedMissionAttemptSnapshot(badDb, mission.mission_id, mission.owner_device_id, attempt.attempt_id), /tampered/);
  const missingDb = bridgeDb({ snapshotRow: null });
  await assert.rejects(recordVerifiedMissionHostResult(missingDb, {
    missionId: mission.mission_id, ownerDeviceId: mission.owner_device_id,
    attemptId: attempt.attempt_id, taskId: task.task_id,
    snapshotSha256: pinned.snapshotSha256, response, verifyReceipt: async () => true,
  }), /persisted attempt snapshot/);
  assert.equal(missingDb.batches.length, 0);
});

test("synchronizes a verified result despite canonical JSON key ordering and rejects conflicts", async () => {
  const { pinned, response } = await verifiedFixture();
  const snapshotRow = {
    attempt_snapshot_json: pinned.snapshotJson,
    attempt_snapshot_sha256: pinned.snapshotSha256,
  };
  const db = bridgeDb({ snapshotRow });
  await recordVerifiedMissionHostResult(db, {
    missionId: mission.mission_id, ownerDeviceId: mission.owner_device_id,
    attemptId: attempt.attempt_id, taskId: task.task_id,
    snapshotSha256: pinned.snapshotSha256, response, verifyReceipt: async () => true,
  });
  assert.equal(db.batches.length, 1);
  assert.equal(db.batches[0].length, 4);

  const conflictDb = bridgeDb({ snapshotRow, batchChanges: [1, 0, 1, 0] });
  await assert.rejects(recordVerifiedMissionHostResult(conflictDb, {
    missionId: mission.mission_id, ownerDeviceId: mission.owner_device_id,
    attemptId: attempt.attempt_id, taskId: task.task_id,
    snapshotSha256: pinned.snapshotSha256, response, verifyReceipt: async () => true,
  }), /conflicted/);
});


test("re-verifies the signed receipt inside the persistence boundary instead of trusting caller flags", async () => {
  const { pinned, response } = await verifiedFixture();
  const snapshotRow = {
    attempt_snapshot_json: pinned.snapshotJson,
    attempt_snapshot_sha256: pinned.snapshotSha256,
  };
  const db = bridgeDb({ snapshotRow });
  await assert.rejects(recordVerifiedMissionHostResult(db, {
    missionId: mission.mission_id, ownerDeviceId: mission.owner_device_id,
    attemptId: attempt.attempt_id, taskId: task.task_id,
    snapshotSha256: pinned.snapshotSha256, response,
    verifyReceipt: async () => false,
  }), /signature is invalid or untrusted/);
  assert.equal(db.batches.length, 0);
});
