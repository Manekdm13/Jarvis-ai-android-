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
  owner_id: string;
  mission_id: string;
  attempt_id: string;
  task_id: string;
  workspace_digest: string;
  fencing_token: string;
  command_profile: string;
  allowed_paths: string[];
  resource_limits: Record<string, number>;
  network_policy: "deny_all";
  issued_at_ms: number;
  expires_at_ms: number;
  signing_key_id: string;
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
  let decoded = value;
  if (typeof decoded === "string") {
    try { decoded = JSON.parse(decoded); }
    catch { throw new MissionHostBridgeError("Approved resource limits are malformed JSON."); }
  }
  if (!decoded || typeof decoded !== "object" || Array.isArray(decoded)) {
    throw new MissionHostBridgeError("Approved resource limits are missing.");
  }
  const limits = decoded as Record<string, unknown>;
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

function validateMissionBudgets(value: unknown): {
  max_attempts: number; max_wall_seconds: number;
  max_parallel_tasks: number; max_output_bytes: number;
} {
  let decoded = value;
  if (typeof decoded === "string") {
    try { decoded = JSON.parse(decoded); }
    catch { throw new MissionHostBridgeError("Canonical mission resource budgets are malformed JSON."); }
  }
  if (!decoded || typeof decoded !== "object" || Array.isArray(decoded)) {
    throw new MissionHostBridgeError("Canonical mission resource budgets are missing.");
  }
  const budgets = decoded as Record<string, unknown>;
  const keys = ["max_attempts", "max_wall_seconds", "max_parallel_tasks", "max_output_bytes"];
  if (Object.keys(budgets).sort().join(",") !== [...keys].sort().join(",")) {
    throw new MissionHostBridgeError("Canonical mission resource budgets do not have the exact required fields.");
  }
  const result: Record<string, number> = {};
  const caps: Record<string, number> = {
    max_attempts: 5, max_wall_seconds: 3600, max_parallel_tasks: 4, max_output_bytes: 20_000_000,
  };
  for (const key of keys) {
    const number = budgets[key];
    if (typeof number !== "number" || !Number.isSafeInteger(number) || number <= 0 || number > caps[key]) {
      throw new MissionHostBridgeError("Canonical mission resource budget " + key + " is invalid.");
    }
    result[key] = number;
  }
  return result as {
    max_attempts: number; max_wall_seconds: number;
    max_parallel_tasks: number; max_output_bytes: number;
  };
}

function validatePathList(value: unknown, field: string): string[] {
  let decoded = value;
  if (typeof decoded === "string") {
    try { decoded = JSON.parse(decoded); }
    catch { throw new MissionHostBridgeError(field + " is malformed JSON."); }
  }
  if (!Array.isArray(decoded) || decoded.length < 1 || decoded.length > 40) {
    throw new MissionHostBridgeError(field + " must contain 1–40 paths.");
  }
  const forbiddenSegments = new Set([
    ".git", ".ssh", ".aws", ".azure", ".config", ".npm", ".cache", ".env",
    ".npmrc", ".pypirc", ".netrc", "secrets", "secret", "credentials", "credential",
  ]);
  const forbiddenNames = new Set([
    ".env", ".env.local", ".npmrc", ".pypirc", ".netrc", "id_rsa", "id_ed25519",
    "authorized_keys", "google-services.json", "local.properties", "gradle.properties",
    "credentials.json", "service-account.json", "serviceaccount.json",
    "secrets.json", "token.json", "oauth.json",
  ]);
  const paths = decoded.map((path) => {
    if (typeof path !== "string" || !path || path.length > 180 || path.startsWith("/") ||
        path.includes("\\") ||
        path.includes(String.fromCharCode(0)) || Array.from(path).some(ch => ch.charCodeAt(0) < 32 || ch.charCodeAt(0) === 127) ||
        /^[A-Za-z]:/.test(path) ||
        path.split("/").some(part => !part || part === "." || part === "..")) {
      throw new MissionHostBridgeError(field + " contains an unsafe path.");
    }
    const lowered = path.split("/").map(part => part.toLowerCase());
    const name = lowered[lowered.length - 1];
    if (lowered.some(part => forbiddenSegments.has(part)) || forbiddenNames.has(name) ||
        name.startsWith(".env.") || name.startsWith("firebase-adminsdk-") ||
        [".pem", ".key", ".p12", ".pfx", ".keystore", ".jks", ".mobileprovision"].some(suffix => name.endsWith(suffix))) {
      throw new MissionHostBridgeError(field + " contains a protected credential or signing path.");
    }
    return path;
  });
  if (new Set(paths.map(path => path.toLowerCase())).size !== paths.length) {
    throw new MissionHostBridgeError(field + " contains duplicate or case-colliding paths.");
  }
  return paths;
}

function pathWithinMissionScope(path: string, missionPaths: string[]): boolean {
  return missionPaths.some(prefix => path === prefix || path.startsWith(prefix + "/"));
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
  const missionPaths = validatePathList(mission.allowed_paths_json, "Canonical mission path scope");
  const missionBudgets = validateMissionBudgets(mission.resource_limits_json);
  const allowedPaths = validatePathList(ownerApproval?.allowed_paths, "Owner-approved path scope");
  if (!allowedPaths.every(path => pathWithinMissionScope(path, missionPaths))) {
    throw new MissionHostBridgeError("Owner-approved path scope exceeds the immutable canonical mission paths.");
  }
  const resourceLimits = validateLimits(ownerApproval?.resource_limits);
  const leaseDurationMs = attempt.lease_expires_at_ms - now;
  const maximumLeaseMs = Math.min(60 * 60 * 1000, missionBudgets.max_wall_seconds * 1000 + 60_000);
  if (ownerApproval?.network_policy !== "deny_all") {
    throw new MissionHostBridgeError("Owner-approved network policy must be deny_all.");
  }
  if (resourceLimits.wall_clock_ms > missionBudgets.max_wall_seconds * 1000 ||
      resourceLimits.output_bytes > missionBudgets.max_output_bytes ||
      leaseDurationMs < resourceLimits.wall_clock_ms ||
      leaseDurationMs > maximumLeaseMs) {
    throw new MissionHostBridgeError("Owner-approved host limits or attempt lease exceed the canonical mission budgets.");
  }

  const approvalFields = [
    "schema_version", "owner_id", "mission_id", "attempt_id", "task_id", "workspace_digest",
    "fencing_token", "command_profile", "allowed_paths", "resource_limits", "network_policy",
    "issued_at_ms", "expires_at_ms", "signing_key_id", "signature",
  ].sort();
  if (!ownerApproval || Object.keys(ownerApproval).sort().join(",") !== approvalFields.join(",") ||
      ownerApproval.schema_version !== 1 || ownerApproval.mission_id !== missionId ||
      ownerApproval.task_id !== taskId || ownerApproval.attempt_id !== attemptId ||
      ownerApproval.workspace_digest !== workspaceDigest ||
      ownerApproval.command_profile !== commandProfile || ownerApproval.fencing_token !== fencingToken ||
      typeof ownerApproval.owner_id !== "string" || !ownerApproval.owner_id ||
      typeof ownerApproval.signing_key_id !== "string" || !ownerApproval.signing_key_id ||
      typeof ownerApproval.signature !== "string" || !ownerApproval.signature ||
      ownerApproval.network_policy !== "deny_all" ||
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
  // Match the host's approval_scope_digest: bind all authorization fields,
  // but exclude the detached signature and final workspace digest to avoid a
  // manifest/signature cycle. The full signature remains inside the snapshot.
  const approvalScope = { ...ownerApproval } as Record<string, unknown>;
  delete approvalScope.signature;
  delete approvalScope.workspace_digest;
  const ownerApprovalSha256 = await missionHostSha256(canonicalMissionJson(approvalScope));
  const snapshot = {
    schema_version: 1, mission_id: missionId, owner_device_id: ownerDeviceId,
    mission_revision: mission.revision, contract_sha256: mission.contract_sha256,
    task_id: taskId, specialist_id: specialistId, postcondition: task.postcondition,
    risk: task.risk, attempt_id: attemptId, dispatch_id: dispatchId,
    fencing_token: fencingToken, lease_expires_at_ms: attempt.lease_expires_at_ms,
    base_revision: baseRevision, workspace_sha256: workspaceDigest,
    command_profile: commandProfile, checks: [...attempt.checks],
    allowed_paths: [...allowedPaths], resource_limits: resourceLimits,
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
  if (canonicalMissionJson(receipt.enforced_limits) !== canonicalMissionJson(snapshot.resource_limits) ||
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
  const verifiedOutput = response.results[0].output as string;
  const verifiedOutputBytes = new TextEncoder().encode(verifiedOutput);
  if (verifiedOutputBytes.byteLength !== receipt.output_bytes ||
      await missionHostSha256(verifiedOutput) !== receipt.output_digest) {
    throw new MissionHostBridgeError("Execution receipt output byte count or digest does not bind the returned result text.");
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


export interface MissionBridgeD1Statement {
  bind(...values: unknown[]): MissionBridgeD1Statement;
  run(): Promise<{ success: boolean; meta?: { changes?: number } }>;
  first<T = Record<string, unknown>>(): Promise<T | null>;
}
export interface MissionBridgeD1 {
  prepare(sql: string): MissionBridgeD1Statement;
  batch(statements: MissionBridgeD1Statement[]): Promise<Array<{ success: boolean; meta?: { changes?: number } }>>;
}

/** Persist the exact immutable snapshot before a host dispatch can be created. */
export async function persistMissionAttemptSnapshot(
  db: MissionBridgeD1,
  input: { missionId: string; ownerDeviceId: string; attemptId: string;
    snapshot: Record<string, any>; snapshotJson: string; snapshotSha256: string },
): Promise<void> {
  if (!SHA256.test(input.snapshotSha256) ||
      await missionHostSha256(input.snapshotJson) !== input.snapshotSha256 ||
      canonicalMissionJson(input.snapshot) !== input.snapshotJson ||
      input.snapshot.mission_id !== input.missionId ||
      input.snapshot.owner_device_id !== input.ownerDeviceId ||
      input.snapshot.attempt_id !== input.attemptId) {
    throw new MissionHostBridgeError("Attempt snapshot identity or digest is invalid.");
  }
  const result = await db.prepare(
    "UPDATE jarvis_mission_attempts SET owner_device_id = ?, mission_revision = ?, workspace_sha256 = ?, command_profile = ?, allowed_paths_json = ?, resource_limits_json = ?, owner_approval_sha256 = ?, host_identity = ?, guest_image_sha256 = ?, attempt_snapshot_json = ?, attempt_snapshot_sha256 = ?, execution_receipt_json = NULL, receipt_sha256 = NULL, result_json = NULL, result_sha256 = NULL, updated_at_ms = ? WHERE attempt_id = ? AND mission_id = ? AND status = 'issued' AND attempt_snapshot_json IS NULL AND EXISTS (SELECT 1 FROM jarvis_missions WHERE mission_id = ? AND owner_device_id = ? AND revision = ? AND contract_sha256 = ?)"
  ).bind(
    input.ownerDeviceId, input.snapshot.mission_revision, input.snapshot.workspace_sha256,
    input.snapshot.command_profile, JSON.stringify(input.snapshot.allowed_paths),
    JSON.stringify(input.snapshot.resource_limits), input.snapshot.owner_approval_sha256,
    input.snapshot.host_identity, input.snapshot.guest_image_sha256, input.snapshotJson,
    input.snapshotSha256, Date.now(), input.attemptId, input.missionId,
    input.missionId, input.ownerDeviceId, input.snapshot.mission_revision,
    input.snapshot.contract_sha256,
  ).run();
  if (result.meta?.changes !== 1) {
    throw new MissionHostBridgeError("Attempt snapshot was not persisted exactly once against the current canonical mission revision.");
  }
}

/** Owner-scoped read-back; a dispatch adapter must use this persisted copy, never caller memory. */
export async function loadPersistedMissionAttemptSnapshot(
  db: MissionBridgeD1, missionId: string, ownerDeviceId: string, attemptId: string,
): Promise<{ snapshot: Record<string, any>; snapshotJson: string; snapshotSha256: string } | null> {
  const row = await db.prepare(
    "SELECT a.attempt_snapshot_json, a.attempt_snapshot_sha256 FROM jarvis_mission_attempts a JOIN jarvis_missions m ON m.mission_id = a.mission_id WHERE a.mission_id = ? AND m.owner_device_id = ? AND a.attempt_id = ? AND a.status IN ('issued','running')"
  ).bind(missionId, ownerDeviceId, attemptId).first<Record<string, unknown>>();
  if (!row) return null;
  if (typeof row.attempt_snapshot_json !== "string" ||
      typeof row.attempt_snapshot_sha256 !== "string" ||
      !SHA256.test(row.attempt_snapshot_sha256) ||
      await missionHostSha256(row.attempt_snapshot_json) !== row.attempt_snapshot_sha256) {
    throw new MissionHostBridgeError("Persisted attempt snapshot is missing or has been tampered with.");
  }
  let snapshot: unknown;
  try { snapshot = JSON.parse(row.attempt_snapshot_json); }
  catch { throw new MissionHostBridgeError("Persisted attempt snapshot is malformed."); }
  if (!snapshot || typeof snapshot !== "object" || Array.isArray(snapshot) ||
      canonicalMissionJson(snapshot) !== row.attempt_snapshot_json) {
    throw new MissionHostBridgeError("Persisted attempt snapshot is not canonical JSON.");
  }
  return { snapshot: snapshot as Record<string, any>, snapshotJson: row.attempt_snapshot_json,
    snapshotSha256: row.attempt_snapshot_sha256 };
}

/**
 * Atomically record a verifier-accepted host result in the canonical attempt,
 * task, mission revision, and event ledgers. This records task completion only;
 * it deliberately does not mark the whole mission completed or promote a capability.
 */
export async function recordVerifiedMissionHostResult(
  db: MissionBridgeD1,
  input: {
    missionId: string; ownerDeviceId: string; attemptId: string; taskId: string;
    snapshotSha256: string; response: Record<string, any>;
    verifyReceipt: HostResultVerificationInput["verifyReceipt"];
  },
): Promise<void> {
  const persisted = await loadPersistedMissionAttemptSnapshot(
    db, input.missionId, input.ownerDeviceId, input.attemptId,
  );
  if (!persisted || persisted.snapshotSha256 !== input.snapshotSha256 ||
      persisted.snapshot.mission_id !== input.missionId ||
      persisted.snapshot.owner_device_id !== input.ownerDeviceId ||
      persisted.snapshot.attempt_id !== input.attemptId ||
      persisted.snapshot.task_id !== input.taskId) {
    throw new MissionHostBridgeError("Verified result has no matching owner-scoped persisted attempt snapshot.");
  }
  const pinned = persisted.snapshot;
  // Never trust a caller-supplied "verified" boolean or digest. Re-run the
  // complete receipt verifier inside the persistence boundary against the
  // exact snapshot read back from D1 and a verifier backed by pinned key config.
  const verified = await verifyPinnedMissionHostResult({
    response: input.response,
    snapshot: pinned,
    snapshotSha256: persisted.snapshotSha256,
    verifyReceipt: input.verifyReceipt,
  });
  const mission = await db.prepare(
    "SELECT state, revision FROM jarvis_missions WHERE mission_id = ? AND owner_device_id = ?"
  ).bind(input.missionId, input.ownerDeviceId).first<Record<string, unknown>>();
  if (!mission || !["dispatching", "running", "recovering"].includes(String(mission.state)) ||
      !Number.isSafeInteger(mission.revision) || Number(mission.revision) < 1 ||
      verified.accepted !== true || verified.attemptId !== input.attemptId ||
      !SHA256.test(input.snapshotSha256) || !SHA256.test(verified.receiptSha256) ||
      !SHA256.test(verified.resultSha256) ||
      input.response.attempt_id !== input.attemptId ||
      input.response.mission_id !== input.missionId) {
    throw new MissionHostBridgeError("Verified host result does not match an active canonical mission attempt.");
  }
  const now = Date.now();
  const expectedRevision = Number(mission.revision);
  const nextRevision = expectedRevision + 1;
  const resultJson = canonicalMissionJson({
    request_id: input.response.request_id, attempt_id: input.response.attempt_id,
    mission_id: input.response.mission_id, host_id: input.response.host_id,
    base_revision: input.response.base_revision, revision: input.response.revision,
    workspace_digest: input.response.workspace_digest, checks: input.response.checks,
    results: input.response.results, receipt_sha256: verified.receiptSha256,
  });
  if (await missionHostSha256(resultJson) !== verified.resultSha256) {
    throw new MissionHostBridgeError("Verified result digest does not match the canonical result payload.");
  }
  const receiptJson = canonicalMissionJson(input.response.receipt);
  const attemptUpdate = db.prepare(
    "UPDATE jarvis_mission_attempts SET status = 'succeeded', receipt_sha256 = ?, artifact_sha256 = ?, execution_receipt_json = ?, result_json = ?, result_sha256 = ?, updated_at_ms = ? WHERE attempt_id = ? AND mission_id = ? AND task_id = ? AND status IN ('issued','running') AND attempt_snapshot_sha256 = ? AND lease_expires_at_ms > ?"
  ).bind(verified.receiptSha256, input.response.receipt.output_digest, receiptJson,
    resultJson, verified.resultSha256, now, input.attemptId, input.missionId,
    input.taskId, input.snapshotSha256, now);
  const taskUpdate = db.prepare(
    "UPDATE jarvis_mission_tasks SET state = 'completed', output_reference = ?, checkpoint_json = ?, updated_at_ms = ? WHERE mission_id = ? AND task_id = ? AND state IN ('assigned','running','validating') AND EXISTS (SELECT 1 FROM jarvis_mission_attempts WHERE attempt_id = ? AND status = 'succeeded' AND receipt_sha256 = ?)"
  ).bind("jarvis-attempt:" + input.attemptId,
    JSON.stringify({ attempt_id: input.attemptId, receipt_sha256: verified.receiptSha256,
      result_sha256: verified.resultSha256 }), now, input.missionId, input.taskId,
    input.attemptId, verified.receiptSha256);
  const missionUpdate = db.prepare(
    "UPDATE jarvis_missions SET revision = ?, checkpoint_json = ?, updated_at_ms = ? WHERE mission_id = ? AND owner_device_id = ? AND state = ? AND revision = ?"
  ).bind(nextRevision, JSON.stringify({ last_verified_attempt_id: input.attemptId,
    last_verified_receipt_sha256: verified.receiptSha256,
    last_verified_result_sha256: verified.resultSha256 }), now,
    input.missionId, input.ownerDeviceId, String(mission.state), expectedRevision);
  const event = db.prepare(
    "INSERT INTO jarvis_mission_events (mission_id, sequence, event_type, from_state, to_state, payload_json, created_at_ms) SELECT ?, ?, 'mission.attempt.verified', ?, ?, ?, ? WHERE EXISTS (SELECT 1 FROM jarvis_missions WHERE mission_id = ? AND owner_device_id = ? AND revision = ?)"
  ).bind(input.missionId, nextRevision, String(mission.state), String(mission.state),
    JSON.stringify({ attempt_id: input.attemptId, task_id: input.taskId,
      receipt_sha256: verified.receiptSha256, result_sha256: verified.resultSha256 }),
    now, input.missionId, input.ownerDeviceId, nextRevision);
  const results = await db.batch([attemptUpdate, taskUpdate, missionUpdate, event]);
  if (results.length !== 4 || results.some(result => result.meta?.changes !== 1)) {
    throw new MissionHostBridgeError("Canonical result synchronization conflicted; no completion may be inferred.");
  }
}
