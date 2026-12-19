/**
 * Canonical D1-backed mission contract shared by the gateway and durable workflow.
 * This module owns state validation only; it never executes source or grants permissions.
 */
export type MissionState =
  | "created" | "planning" | "awaiting_approval" | "host_qualification"
  | "dispatching" | "running" | "validating" | "recovering"
  | "completed" | "failed" | "blocked" | "cancelled";

export interface D1ResultLike { success: boolean; meta?: { changes?: number }; results?: unknown[]; }
export interface D1StatementLike {
  bind(...values: unknown[]): D1StatementLike;
  first<T = Record<string, unknown>>(): Promise<T | null>;
  all<T = Record<string, unknown>>(): Promise<{ results: T[] }>;
  run(): Promise<D1ResultLike>;
}
export interface D1DatabaseLike {
  prepare(sql: string): D1StatementLike;
  batch<T = D1ResultLike>(statements: D1StatementLike[]): Promise<T[]>;
}
export interface MissionTaskInput {
  id: string;
  specialist_id: string;
  depends_on?: string[];
  input_schema: Record<string, unknown>;
  postcondition: string;
  risk: "low" | "medium" | "high" | "critical";
}
export interface MissionCreateInput {
  mission_id: string;
  objective: string;
  plan: MissionTaskInput[];
  capability_requirements?: string[];
  resource_limits: { max_attempts: number; max_wall_seconds: number; max_parallel_tasks: number; max_output_bytes: number };
  allowed_paths: string[];
  retry_budget: number;
}
const STATES = new Set<MissionState>([
  "created","planning","awaiting_approval","host_qualification","dispatching",
  "running","validating","recovering","completed","failed","blocked","cancelled"
]);
const TRANSITIONS: Record<MissionState, MissionState[]> = {
  created: ["planning","blocked","cancelled"],
  planning: ["awaiting_approval","blocked","failed","cancelled"],
  awaiting_approval: ["host_qualification","blocked","cancelled"],
  host_qualification: ["dispatching","blocked","cancelled"],
  dispatching: ["running","recovering","blocked","failed","cancelled"],
  running: ["validating","recovering","blocked","failed","cancelled"],
  validating: ["completed","recovering","blocked","failed","cancelled"],
  recovering: ["dispatching","running","validating","blocked","failed","cancelled"],
  completed: [], failed: ["recovering","cancelled"], blocked: ["planning","awaiting_approval","host_qualification","recovering","cancelled"], cancelled: []
};
const ID = /^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$/;
const SHA256 = /^[a-f0-9]{64}$/;

export class MissionContractError extends Error {}
function json(value: unknown): string {
  return JSON.stringify(value);
}
function validatePlan(tasks: MissionTaskInput[]): void {
  if (!Array.isArray(tasks) || tasks.length < 1 || tasks.length > 30) throw new MissionContractError("Mission plan must contain 1–30 tasks.");
  const ids = new Set<string>();
  for (const task of tasks) {
    if (!task || typeof task !== "object" || !ID.test(task.id) || ids.has(task.id)) throw new MissionContractError("Task IDs must be unique valid identifiers.");
    ids.add(task.id);
    if (!/^[a-z][a-z0-9_.-]{1,63}$/.test(task.specialist_id)) throw new MissionContractError("Specialist identity is invalid.");
    if (!Array.isArray(task.depends_on || []) || (task.depends_on || []).some((value) => typeof value !== "string")) throw new MissionContractError("Task dependencies are invalid.");
    if (!task.input_schema || typeof task.input_schema !== "object" || Array.isArray(task.input_schema)) throw new MissionContractError("Task input schema is required.");
    if (typeof task.postcondition !== "string" || task.postcondition.trim().length < 8 || task.postcondition.length > 500) throw new MissionContractError("A measurable task postcondition is required.");
    if (!["low","medium","high","critical"].includes(task.risk)) throw new MissionContractError("Task risk classification is invalid.");
  }
  const graph = new Map(tasks.map((task) => [task.id, task.depends_on || []]));
  const visiting = new Set<string>(), visited = new Set<string>();
  const visit = (id: string): void => {
    if (visiting.has(id)) throw new MissionContractError("Mission dependency graph contains a cycle.");
    if (visited.has(id)) return;
    visiting.add(id);
    for (const dependency of graph.get(id) || []) {
      if (!graph.has(dependency)) throw new MissionContractError("Task dependency references an unknown task.");
      visit(dependency);
    }
    visiting.delete(id); visited.add(id);
  };
  for (const id of graph.keys()) visit(id);
}
export function validateMissionInput(input: MissionCreateInput): void {
  if (!input || typeof input !== "object" || !ID.test(input.mission_id)) throw new MissionContractError("Stable mission ID is invalid.");
  if (typeof input.objective !== "string" || !input.objective.trim() || input.objective.length > 4000) throw new MissionContractError("Original objective must contain 1–4000 characters.");
  validatePlan(input.plan);
  if (!Array.isArray(input.allowed_paths) || input.allowed_paths.length < 1 || input.allowed_paths.length > 40 ||
      input.allowed_paths.some((path) => typeof path !== "string" || !path || path.startsWith("/") || path.split("/").includes("..") || path.includes("\\") || path.length > 200)) {
    throw new MissionContractError("Allowed paths must be bounded repository-relative paths.");
  }
  const limits = input.resource_limits;
  if (!limits || !Number.isInteger(limits.max_attempts) || limits.max_attempts < 1 || limits.max_attempts > 5 ||
      !Number.isInteger(limits.max_wall_seconds) || limits.max_wall_seconds < 1 || limits.max_wall_seconds > 3600 ||
      !Number.isInteger(limits.max_parallel_tasks) || limits.max_parallel_tasks < 1 || limits.max_parallel_tasks > 4 ||
      !Number.isInteger(limits.max_output_bytes) || limits.max_output_bytes < 1024 || limits.max_output_bytes > 20_000_000) {
    throw new MissionContractError("Mission resource limits exceed the approved bounded profile.");
  }
  if (!Number.isInteger(input.retry_budget) || input.retry_budget < 0 || input.retry_budget > 5) throw new MissionContractError("Mission retry budget is invalid.");
  if (input.capability_requirements && (!Array.isArray(input.capability_requirements) || input.capability_requirements.length > 40 ||
      input.capability_requirements.some((value) => typeof value !== "string" || !/^[a-z][a-z0-9_.:-]{1,95}$/.test(value)))) {
    throw new MissionContractError("Capability requirements are invalid.");
  }
}
export async function createCanonicalMission(db: D1DatabaseLike, input: MissionCreateInput, ownerDeviceId: string): Promise<Record<string, unknown>> {
  if (typeof ownerDeviceId !== "string" || !/^[A-Za-z0-9._:-]{1,128}$/.test(ownerDeviceId)) throw new MissionContractError("Authenticated owner device identity is invalid.");
  validateMissionInput(input);
  const objective = input.objective.trim();
  const objectiveHash = await sha256(objective);
  const contractHash = await sha256(json({ objective, plan: input.plan, capability_requirements: input.capability_requirements || [], resource_limits: input.resource_limits, allowed_paths: [...new Set(input.allowed_paths)], retry_budget: input.retry_budget }));
  const now = Date.now();
  const mission = db.prepare(
    "INSERT OR IGNORE INTO jarvis_missions (mission_id, owner_device_id, objective, objective_sha256, contract_sha256, state, revision, plan_json, capability_requirements_json, resource_limits_json, allowed_paths_json, retry_budget, workflow_instance_id, created_at_ms, updated_at_ms) VALUES (?, ?, ?, ?, ?, 'created', 1, ?, ?, ?, ?, ?, ?, ?, ?)"
  ).bind(input.mission_id, ownerDeviceId, objective, objectiveHash, contractHash, json(input.plan), json(input.capability_requirements || []),
    json(input.resource_limits), json([...new Set(input.allowed_paths)]), input.retry_budget, input.mission_id, now, now);
  const statements = [mission];
  for (const task of input.plan) {
    statements.push(db.prepare(
      "INSERT OR IGNORE INTO jarvis_mission_tasks (mission_id, task_id, specialist_id, depends_on_json, input_schema_json, postcondition, risk, state, attempts, created_at_ms, updated_at_ms) SELECT ?, ?, ?, ?, ?, ?, ?, 'pending', 0, ?, ? WHERE EXISTS (SELECT 1 FROM jarvis_missions WHERE mission_id = ? AND owner_device_id = ? AND objective_sha256 = ? AND contract_sha256 = ?)"
    ).bind(input.mission_id, task.id, task.specialist_id, json(task.depends_on || []), json(task.input_schema), task.postcondition, task.risk, now, now, input.mission_id, ownerDeviceId, objectiveHash, contractHash));
  }
  statements.push(db.prepare(
    "INSERT OR IGNORE INTO jarvis_mission_events (mission_id, sequence, event_type, from_state, to_state, payload_json, created_at_ms) SELECT ?, 1, 'mission.created', NULL, 'created', ?, ? WHERE EXISTS (SELECT 1 FROM jarvis_missions WHERE mission_id = ? AND owner_device_id = ? AND objective_sha256 = ? AND contract_sha256 = ?)"
  ).bind(input.mission_id, json({ objective_sha256: objectiveHash, contract_sha256: contractHash, task_count: input.plan.length }), now, input.mission_id, ownerDeviceId, objectiveHash, contractHash));
  await db.batch(statements);
  const existing = await db.prepare("SELECT * FROM jarvis_missions WHERE mission_id = ? AND owner_device_id = ?").bind(input.mission_id, ownerDeviceId).first<Record<string, unknown>>();
  if (!existing || existing.owner_device_id !== ownerDeviceId || existing.objective_sha256 !== objectiveHash || existing.contract_sha256 !== contractHash) throw new MissionContractError("Mission ID already exists with a different immutable objective or mission contract.");
  const taskRows = await db.prepare("SELECT task_id, specialist_id, depends_on_json, state, attempts FROM jarvis_mission_tasks WHERE mission_id = ? ORDER BY task_id").bind(input.mission_id).all();
  return { ...existing, tasks: taskRows.results };
}
export async function loadCanonicalMission(db: D1DatabaseLike, missionId: string, ownerDeviceId?: string): Promise<Record<string, unknown> | null> {
  if (!ID.test(missionId)) throw new MissionContractError("Mission ID is invalid.");
  if (ownerDeviceId !== undefined && (typeof ownerDeviceId !== "string" || !/^[A-Za-z0-9._:-]{1,128}$/.test(ownerDeviceId))) throw new MissionContractError("Authenticated owner device identity is invalid.");
  const mission = ownerDeviceId === undefined
    ? await db.prepare("SELECT * FROM jarvis_missions WHERE mission_id = ?").bind(missionId).first<Record<string, unknown>>()
    : await db.prepare("SELECT * FROM jarvis_missions WHERE mission_id = ? AND owner_device_id = ?").bind(missionId, ownerDeviceId).first<Record<string, unknown>>();
  if (!mission) return null;
  const tasks = await db.prepare("SELECT * FROM jarvis_mission_tasks WHERE mission_id = ? ORDER BY task_id").bind(missionId).all();
  return { ...mission, tasks: tasks.results };
}
export async function transitionCanonicalMission(
  db: D1DatabaseLike, missionId: string, expectedState: MissionState, expectedRevision: number,
  nextState: MissionState, eventType: string, payload: Record<string, unknown>
): Promise<void> {
  if (!STATES.has(expectedState) || !STATES.has(nextState) || !TRANSITIONS[expectedState].includes(nextState)) throw new MissionContractError("Mission state transition is not permitted.");
  if (!Number.isInteger(expectedRevision) || expectedRevision < 1 || !/^[a-z][a-z0-9_.-]{1,95}$/.test(eventType)) throw new MissionContractError("Mission transition metadata is invalid.");
  const encodedPayload = json(payload);
  if (!payload || typeof payload !== "object" || Array.isArray(payload) || encodedPayload.length > 16_384) throw new MissionContractError("Mission checkpoint payload must be a bounded JSON object.");
  if (nextState === "host_qualification") {
    if (expectedState !== "awaiting_approval" || payload.host_qualified !== true ||
        typeof payload.workspace_sha256 !== "string" || !SHA256.test(payload.workspace_sha256) ||
        typeof payload.host_attestation_sha256 !== "string" || !SHA256.test(payload.host_attestation_sha256) ||
        typeof payload.owner_approval_sha256 !== "string" || !SHA256.test(payload.owner_approval_sha256) ||
        !Number.isSafeInteger(payload.approval_expires_at_ms) || Number(payload.approval_expires_at_ms) <= Date.now()) {
      throw new MissionContractError("Host qualification requires fresh owner approval and independent host attestation bound to the workspace.");
    }
  }
  if (nextState === "dispatching" && (typeof payload.attempt_id !== "string" || !ID.test(payload.attempt_id) ||
      typeof payload.workspace_sha256 !== "string" || !SHA256.test(payload.workspace_sha256) ||
      typeof payload.command_profile !== "string" || !/^[a-z][a-z0-9-]{1,63}$/.test(payload.command_profile))) {
    throw new MissionContractError("Dispatch requires a bound attempt, workspace digest, and fixed command profile.");
  }
  if (nextState === "running" && (typeof payload.attempt_id !== "string" || !ID.test(payload.attempt_id) ||
      typeof payload.dispatch_id !== "string" || !ID.test(payload.dispatch_id) ||
      typeof payload.fencing_token !== "string" || !SHA256.test(payload.fencing_token))) {
    throw new MissionContractError("Running state requires a fenced authenticated dispatch attempt.");
  }
  if (nextState === "validating" && (typeof payload.attempt_id !== "string" || !ID.test(payload.attempt_id) ||
      typeof payload.receipt_sha256 !== "string" || !SHA256.test(payload.receipt_sha256))) {
    throw new MissionContractError("Validation requires an attempt-bound execution receipt.");
  }
  if (nextState === "completed") {
    if (expectedState !== "validating" || payload.verified !== true ||
        typeof payload.attempt_id !== "string" || !ID.test(payload.attempt_id) ||
        typeof payload.receipt_sha256 !== "string" || !SHA256.test(payload.receipt_sha256) ||
        typeof payload.artifact_sha256 !== "string" || !SHA256.test(payload.artifact_sha256) ||
        typeof payload.independent_verification_id !== "string" || payload.independent_verification_id.length < 8) {
      throw new MissionContractError("Completion requires an independently verified attempt receipt and artifact digest.");
    }
  }
  const now = Date.now();
  const update = db.prepare(
    "UPDATE jarvis_missions SET state = ?, revision = revision + 1, checkpoint_json = ?, updated_at_ms = ? WHERE mission_id = ? AND state = ? AND revision = ?"
  ).bind(nextState, json(payload), now, missionId, expectedState, expectedRevision);
  const event = db.prepare(
    "INSERT INTO jarvis_mission_events (mission_id, sequence, event_type, from_state, to_state, payload_json, created_at_ms) SELECT ?, ?, ?, ?, ?, ?, ? WHERE EXISTS (SELECT 1 FROM jarvis_missions WHERE mission_id = ? AND state = ? AND revision = ?)"
  ).bind(missionId, expectedRevision + 1, eventType, expectedState, nextState, json(payload), now,
    missionId, nextState, expectedRevision + 1);
  const results = await db.batch([update, event]);
  if (!results[0]?.meta || results[0].meta.changes !== 1 || !results[1]?.meta || results[1].meta.changes !== 1) {
    throw new MissionContractError("Mission revision conflict; reload the canonical ledger before retrying.");
  }
}
export async function appendMissionAttempt(
  db: D1DatabaseLike, input: { missionId: string; taskId: string; attemptId: string; dispatchId: string; fencingToken: string; leaseExpiresAtMs: number }
): Promise<void> {
  if (!ID.test(input.missionId) || !ID.test(input.taskId) || !ID.test(input.attemptId) ||
      !ID.test(input.dispatchId) || !/^[a-f0-9]{64}$/.test(input.fencingToken) ||
      !Number.isSafeInteger(input.leaseExpiresAtMs) || input.leaseExpiresAtMs <= Date.now()) {
    throw new MissionContractError("Attempt identity, fencing token, or lease is invalid.");
  }
  const mission = await loadCanonicalMission(db, input.missionId);
  if (!mission || !["dispatching","running","recovering"].includes(String(mission.state))) throw new MissionContractError("Mission is not in an executable state.");
  const task = (mission.tasks as Array<Record<string, unknown>>).find((row) => row.task_id === input.taskId);
  if (!task) throw new MissionContractError("Attempt task is not part of this mission.");
  await db.prepare(
    "INSERT INTO jarvis_mission_attempts (attempt_id, mission_id, task_id, dispatch_id, fencing_token, status, lease_expires_at_ms, created_at_ms, updated_at_ms) VALUES (?, ?, ?, ?, ?, 'issued', ?, ?, ?)"
  ).bind(input.attemptId, input.missionId, input.taskId, input.dispatchId, input.fencingToken, input.leaseExpiresAtMs, Date.now(), Date.now()).run();
}
async function sha256(value: string): Promise<string> {
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(value));
  return Array.from(new Uint8Array(digest), (byte) => byte.toString(16).padStart(2, "0")).join("");
}
