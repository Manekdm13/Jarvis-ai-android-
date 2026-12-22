/**
 * Trusted boundary helpers for the canonical mission <-> Firecracker host bridge.
 *
 * These functions only construct and verify evidence. They never dispatch work,
 * grant permissions, or mark a mission complete. Callers must persist the exact
 * returned snapshot before dispatch and persist a verified receipt before state
 * transitions. Missing verifier/configuration always fails closed.
 */
const SHA256 = /^[a-f0-9]{64}$/;
const COMMIT = /^[a-f0-9]{40}$/;
const ID = /^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$/;
const PROFILES: Record<string, string> = {
  "python-tests": "python_tests",
  "python-compile": "python_compile",
  "worker-specialists": "worker_specialist_tests",
};
const RESOURCE_KEYS = [
  "cpu_millis", "memory_bytes", "disk_bytes", "pids", "wall_clock_ms", "output_bytes",
] as const;
const RESOURCE_CAPS: Record<string, number> = {
  cpu_millis: 16_000, memory_bytes: 16 * 1024 ** 3, disk_bytes: 10 * 1024 ** 3,
  pids: 512, wall_clock_ms: 60 * 60 * 1000, output_bytes: 64 * 1024 ** 2,
};

export class MissionHostBridgeError extends Error {}

export function canonicalMissionJson(value: unknown): string {
  if (value === null || typeof value !== "object" || Array.isArray(value)) {
    throw new MissionHostBridgeError("Evidence must be a JSON object.");
  }
  const sort = (item: any): any => {
    if (Array.isArray(item)) return item.map(sort);
    if (item && typeof item === "object") {
      return Object.fromEntries(Object.keys(item).sort().map(key => [key, sort(item[key])]));
    }
    if (typeof item === "number" && !Number.isFinite(item)) {
      throw new MissionHostBridgeError("Evidence contains a non-finite number.");
    }
    return item;
  };
  return JSON.stringify(sort(value));
}

export async function missionHostSha256(value: string): Promise<string> {
  const bytes = new TextEncoder().encode(value);
  const digest = await crypto.subtle.digest("SHA-256", bytes);
  return Array.from(new Uint8Array(digest), byte => byte.toString(16).padStart(2, "0")).join("");
}

export interface OwnerAttemptApproval {
  schema_version: 1;
  mission_id: string;
  task_id: string;
  attempt_id: string;
  owner_id: string;
  signing_key_id: string;
  issued_at_ms: number;
  expires_at_ms: number;
  base_revision: string;
  workspace_digest: string;
  command_profile: string;
  fencing_token: string;
  signature: string;
}

export interface AttemptSnapshotInput {
  mission: Record<string, any>;
  task: Record<string, any>;
  attempt: {
    attempt_id: string; dispatch_id: string; fencing_token: string;
    lease_expires_at_ms: number; base_revision: string; workspace_sha256: string;
    command_profile: string; checks: string[]; host_identity: string; guest_image_sha256: string;
  };
  ownerApproval: OwnerAttemptApproval;
  verifyOwnerApproval: (canonicalUnsignedApproval: string, signature: string, keyId: string) => Promise<boolean>;
  nowMs?: number;
}

function requireString(value: unknown, pattern: RegExp, field: string): string {
  if (typeof value !== "string" || !pattern.test(value)) {
    throw new MissionHostBridgeError(field + " is invalid.");
  }
  return value;
}

function validateLimits(value: unknown): Record<string, number> {
  if (!value || typeof value !== "object" || Array.isArray(value)) {
    throw new MissionHostBridgeError("Approved resource limits are missing.");
  }
  const limits = value as Record<string, unknown>;
  if (Object.keys(limits).sort().join(",") !== [...RESOURCE_KEYS].sort().join(",")) {
    throw new MissionHostBridgeError("Approved resource limits do not have the exact required fields.");
  }
  const result: Record<string, number> = {};
  for (const key of RESOURCE_KEYS) {
    const number = limits[key];
    if (typeof number !== "number" || !Number.isSafeInteger(number) || number <= 0 || number > RESOURCE_CAPS[key]) {
      throw new MissionHostBridgeError("Approved resource limit " + key + " is outside the hard cap.");
    }
    result[key] = number;
  }
  return result;
}

/** Build a snapshot from the verified D1 mission/task rows and a fresh owner signature. */
export async function buildPinnedMissionAttemptSnapshot(input: AttemptSnapshotInput): Promise<{
  snapshot: Record<string, unknown>; snapshotJson: string; snapshotSha256: string;
}> {
  const { mission, task, attempt, ownerApproval } = input;
  const now = input.nowMs ?? Date.now();
  if (!mission || !task || !attempt || typeof input.verifyOwnerApproval !== "function") {
    throw new MissionHostBridgeError("Canonical mission, task, attempt, and owner verifier are required.");
  }
  if (!["dispatching", "running", "recovering"].includes(String(mission.state))) {
    throw new MissionHostBridgeError("Mission is not in an authorized execution state.");
  }
  if (!Number.isSafeInteger(mission.revision) || mission.revision < 1 ||
      !SHA256.test(String(mission.contract_sha256))) {
    throw new MissionHostBridgeError("Canonical mission revision or contract digest is invalid.");
  }
  const missionId = requireString(mission.mission_id, ID, "Mission ID");
  const ownerDeviceId = requireString(mission.owner_device_id, /^[A-Za-z0-9._:-]{1,128}$/, "Owner device ID");
  const taskId = requireString(task.task_id, ID, "Task ID");
  const specialistId = requireString(task.specialist_id, /^[a-z][a-z0-9_.-]{1,63}$/, "Specialist ID");
  if (task.state !== "assigned" && task.state !== "pending" && task.state !== "ready") {
    throw new MissionHostBridgeError("Task is not in a claimable attempt state.");
  }
  if (!["low", "medium", "high", "critical"].includes(String(task.risk)) ||
      typeof task.postcondition !== "string" || task.postcondition.trim().length < 8) {
    throw new MissionHostBridgeError("Task postcondition or risk classification is invalid.");
  }
  const attemptId = requireString(attempt.attempt_id, ID, "Attempt ID");
  const dispatchId = requireString(attempt.dispatch_id, ID, "Dispatch ID");
  const fencingToken = requireString(attempt.fencing_token, /^[a-f0-9]{64}$/, "Fencing token");
  const baseRevision = requireString(attempt.base_revision, COMMIT, "Base revision");
  const workspaceDigest = requireString(attempt.workspace_sha256, SHA256, "Workspace digest");
  const guestImageDigest = requireString(attempt.guest_image_sha256, SHA256, "Guest image digest");
  const hostIdentity = requireString(attempt.host_identity, /^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$/, "Host identity");
  const commandProfile = requireString(attempt.command_profile, /^[a-z][a-z0-9-]{1,63}$/, "Command profile");
  if (PROFILES[commandProfile] === undefined ||
      !Array.isArray(attempt.checks) || attempt.checks.length !== 1 ||
      attempt.checks[0] !== PROFILES[commandProfile]) {
    throw new MissionHostBridgeError("Command profile must map to exactly one fixed allowlisted check.");
  }
  if (!Number.isSafeInteger(attempt.lease_expires_at_ms) ||
      attempt.lease_expires_at_ms <= now || attempt.lease_expires_at_ms > now + 60 * 60 * 1000) {
    throw new MissionHostBridgeError("Attempt lease is expired or exceeds the one-hour hard cap.");
  }
  const allowedPaths = mission.allowed_paths_json;
  const resourceLimits = validateLimits(mission.resource_limits_json);
  let parsedPaths: unknown;
  try { parsedPaths = typeof allowedPaths === "string" ? JSON.parse(allowedPaths) : allowedPaths; }
  catch { throw new MissionHostBridgeError("Canonical allowed-path contract is malformed."); }
  if (!Array.isArray(parsedPaths) || parsedPaths.length < 1 || parsedPaths.length > 40 ||
      !parsedPaths.every(path => typeof path === "string" && path.length > 0 && path.length <= 200 &&
        !path.startsWith("/") && !path.includes("\\") &&
        !path.split("/").some((part: string) => !part || part === "." || part === ".."))) {
    throw new MissionHostBridgeError("Canonical allowed-path contract is unsafe.");
  }

  const approvalFields = [
    "schema_version", "mission_id", "task_id", "attempt_id", "owner_id", "signing_key_id",
    "issued_at_ms", "expires_at_ms", "base_revision", "workspace_digest", "command_profile",
    "fencing_token", "signature",
  ].sort();
  if (!ownerApproval || Object.keys(ownerApproval).sort().join(",") !== approvalFields.join(",") ||
      ownerApproval.schema_version !== 1 || ownerApproval.mission_id !== missionId ||
      ownerApproval.task_id !== taskId || ownerApproval.attempt_id !== attemptId ||
      ownerApproval.base_revision !== baseRevision || ownerApproval.workspace_digest !== workspaceDigest ||
      ownerApproval.command_profile !== commandProfile || ownerApproval.fencing_token !== fencingToken ||
      typeof ownerApproval.owner_id !== "string" || !ownerApproval.owner_id ||
      typeof ownerApproval.signing_key_id !== "string" || !ownerApproval.signing_key_id ||
      typeof ownerApproval.signature !== "string" || !ownerApproval.signature ||
      !Number.isSafeInteger(ownerApproval.issued_at_ms) || !Number.isSafeInteger(ownerApproval.expires_at_ms) ||
      ownerApproval.issued_at_ms > now || ownerApproval.expires_at_ms <= now ||
      ownerApproval.expires_at_ms <= ownerApproval.issued_at_ms ||
      ownerApproval.expires_at_ms - ownerApproval.issued_at_ms > 10 * 60 * 1000) {
    throw new MissionHostBridgeError("Owner approval does not bind this exact attempt snapshot or is expired.");
  }
  const unsignedApproval = { ...ownerApproval } as Record<string, unknown>;
  delete unsignedApproval.signature;
  const approvalPayload = canonicalMissionJson(unsignedApproval);
  if (await input.verifyOwnerApproval(approvalPayload, ownerApproval.signature, ownerApproval.signing_key_id) !== true) {
    throw new MissionHostBridgeError("Owner approval signature was not verified by the pinned owner key.");
  }
  const ownerApprovalSha256 = await missionHostSha256(canonicalMissionJson(ownerApproval));
  const snapshot = {
    schema_version: 1, mission_id: missionId, owner_device_id: ownerDeviceId,
    mission_revision: mission.revision, contract_sha256: mission.contract_sha256,
    task_id: taskId, specialist_id: specialistId, postcondition: task.postcondition,
    risk: task.risk, attempt_id: attemptId, dispatch_id: dispatchId,
    fencing_token: fencingToken, lease_expires_at_ms: attempt.lease_expires_at_ms,
    base_revision: baseRevision, workspace_sha256: workspaceDigest,
    command_profile: commandProfile, checks: [...attempt.checks],
    allowed_paths: [...parsedPaths], resource_limits: resourceLimits,
    host_identity: hostIdentity, guest_image_sha256: guestImageDigest,
    owner_approval_sha256: ownerApprovalSha256,
    approval: ownerApproval, created_at_ms: now,
  };
  const snapshotJson = canonicalMissionJson(snapshot);
  return { snapshot, snapshotJson, snapshotSha256: await missionHostSha256(snapshotJson) };
}

export interface HostResultVerificationInput {
  response: Record<string, any>;
  snapshot: Record<string, any>;
  snapshotSha256: string;
  verifyReceipt: (canonicalReceiptPayload: string, signature: string, keyId: string) => Promise<boolean>;
}

/** Verify host response and detached receipt against the exact pinned attempt. */
export async function verifyPinnedMissionHostResult(input: HostResultVerificationInput): Promise<{
  accepted: true; attemptId: string; receiptSha256: string; resultSha256: string;
}> {
  const { response, snapshot } = input;
  if (!response || response.ok !== true || response.status !== "verified" ||
      response.request_id !== snapshot.dispatch_id || response.attempt_id !== snapshot.attempt_id ||
      response.mission_id !== snapshot.mission_id || response.host_id !== snapshot.host_identity ||
      response.base_revision !== snapshot.base_revision || response.revision !== snapshot.base_revision ||
      response.workspace_digest !== snapshot.workspace_sha256 ||
      JSON.stringify(response.checks) !== JSON.stringify(snapshot.checks)) {
    throw new MissionHostBridgeError("Host result does not match the exact pinned attempt snapshot.");
  }
  if (!SHA256.test(input.snapshotSha256) ||
      await missionHostSha256(canonicalMissionJson(snapshot)) !== input.snapshotSha256) {
    throw new MissionHostBridgeError("Persisted attempt snapshot digest does not match its canonical contents.");
  }
  const receipt = response.receipt;
  if (!receipt || typeof receipt !== "object" || Array.isArray(receipt) ||
      typeof receipt.signature !== "string" || typeof receipt.signing_key_id !== "string" ||
      !receipt.signature || !receipt.signing_key_id || typeof input.verifyReceipt !== "function") {
    throw new MissionHostBridgeError("A signed host execution receipt and pinned verifier are required.");
  }
  const receiptBindings: Record<string, unknown> = {
    attempt_id: snapshot.attempt_id, task_id: snapshot.task_id,
    workspace_digest: snapshot.workspace_sha256, fencing_token: snapshot.fencing_token,
  };
  for (const [key, value] of Object.entries(receiptBindings)) {
    if (receipt[key] !== value) throw new MissionHostBridgeError("Execution receipt " + key + " mismatch.");
  }
  const receiptFields = [
    "schema_version", "attempt_id", "task_id", "approval_scope_digest", "workspace_digest",
    "fencing_token", "sandbox_id", "exit_code", "started_at_ms", "finished_at_ms",
    "output_bytes", "output_digest", "network_policy", "secrets_exposed", "enforced_limits",
    "resource_enforcement", "checks", "teardown", "signing_key_id", "signature",
  ].sort();
  if (Object.keys(receipt).sort().join(",") !== receiptFields.join(",") ||
      receipt.schema_version !== 1 ||
      receipt.approval_scope_digest !== snapshot.owner_approval_sha256 ||
      receipt.network_policy !== "deny_all" || receipt.secrets_exposed !== false ||
      receipt.exit_code !== 0 || typeof receipt.sandbox_id !== "string" || !receipt.sandbox_id) {
    throw new MissionHostBridgeError("Execution receipt schema, approval scope, network policy, or result is invalid.");
  }
  const started = receipt.started_at_ms, finished = receipt.finished_at_ms;
  if (!Number.isSafeInteger(started) || !Number.isSafeInteger(finished) ||
      started < 0 || finished < started || finished - started > snapshot.resource_limits.wall_clock_ms ||
      !Number.isSafeInteger(receipt.output_bytes) || receipt.output_bytes < 0 ||
      receipt.output_bytes > snapshot.resource_limits.output_bytes ||
      !SHA256.test(String(receipt.output_digest))) {
    throw new MissionHostBridgeError("Execution receipt timing, output budget, or output digest is invalid.");
  }
  if (JSON.stringify(receipt.enforced_limits) !== JSON.stringify(snapshot.resource_limits) ||
      !receipt.resource_enforcement || ["cpu", "memory", "disk", "pids", "wall_clock", "output"]
        .some(key => receipt.resource_enforcement[key] !== true)) {
    throw new MissionHostBridgeError("Host did not attest every exact approved OS-enforced resource limit.");
  }
  if (!receipt.checks || typeof receipt.checks !== "object" ||
      snapshot.checks.some((check: string) => receipt.checks[check] !== "passed")) {
    throw new MissionHostBridgeError("One or more required in-sandbox acceptance checks did not pass.");
  }
  const teardown = receipt.teardown;
  if (!teardown || teardown.confirmed !== true || teardown.vm_destroyed !== true ||
      teardown.cgroup_empty !== true || teardown.process_tree_empty !== true ||
      teardown.remaining_processes !== 0 || typeof teardown.observer_id !== "string" ||
      !teardown.observer_id) {
    throw new MissionHostBridgeError("Independent observer did not confirm complete VM and process teardown.");
  }
  if (!Array.isArray(response.results) || response.results.length !== 1 ||
      response.results[0]?.profile !== snapshot.command_profile ||
      response.results[0]?.check !== snapshot.checks[0] ||
      response.results[0]?.exit_code !== 0 ||
      typeof response.results[0]?.output !== "string" ||
      new TextEncoder().encode(response.results[0].output).byteLength > snapshot.resource_limits.output_bytes) {
    throw new MissionHostBridgeError("Host result payload does not match the fixed approved profile/check.");
  }
  const unsignedReceipt = { ...receipt } as Record<string, unknown>;
  delete unsignedReceipt.signature;
  const receiptPayload = canonicalMissionJson(unsignedReceipt);
  if (await input.verifyReceipt(receiptPayload, receipt.signature, receipt.signing_key_id) !== true) {
    throw new MissionHostBridgeError("Host execution receipt signature is invalid or untrusted.");
  }
  const receiptSha256 = await missionHostSha256(canonicalMissionJson(receipt));
  const resultSha256 = await missionHostSha256(canonicalMissionJson({
    request_id: response.request_id, attempt_id: response.attempt_id,
    mission_id: response.mission_id, host_id: response.host_id,
    base_revision: response.base_revision, revision: response.revision,
    workspace_digest: response.workspace_digest, checks: response.checks,
    results: response.results, receipt_sha256: receiptSha256,
  }));
  return { accepted: true, attemptId: snapshot.attempt_id, receiptSha256, resultSha256 };
}
