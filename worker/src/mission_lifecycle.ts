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
    if (!task || typeof task !== "object" || typeof task.id !== "string" || !ID.test(task.id) || ids.has(task.id)) throw new MissionContractError("Task IDs must be unique valid identifiers.");
    ids.add(task.id);
    if (typeof task.specialist_id !== "string" || !/^[a-z][a-z0-9_.-]{1,63}$/.test(task.specialist_id)) throw new MissionContractError("Specialist identity is invalid.");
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
  if (!input || typeof input !== "object" || typeof input.mission_id !== "string" || !ID.test(input.mission_id)) throw new MissionContractError("Stable mission ID is invalid.");
  if (typeof input.objective !== "string" || !input.objective.trim() || input.objective.length > 4000) throw new MissionContractError("Original objective must contain 1–4000 characters.");
  validatePlan(input.plan);
  if (!Array.isArray(input.allowed_paths) || input.allowed_paths.length < 1 || input.allowed_paths.length > 40 ||
      input.allowed_paths.some((path) => typeof path !== "string" || !path || path.startsWith("/") || path.split("/").some((part) => part === ".." || part === "." || part === "") || path.includes("\\") || path.length > 200)) {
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
  const objective = input.objective;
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
  const taskRows = await db.prepare(
    "SELECT task_id, specialist_id, depends_on_json, input_schema_json, postcondition, risk, state, attempts FROM jarvis_mission_tasks WHERE mission_id = ? ORDER BY task_id"
  ).bind(input.mission_id).all();
  // INSERT OR IGNORE makes mission creation retry-safe, but it must not hide
  // a partial, stale, or tampered task ledger for an existing mission ID.
  // Reconcile every persisted task against the immutable contract before
  // allowing the Workflow instance to be treated as created.
  if (taskRows.results.length !== input.plan.length) {
    throw new MissionContractError("Canonical mission task ledger does not match the immutable plan.");
  }
  const persistedById = new Map(
    taskRows.results.map((row: Record<string, unknown>) => [String(row.task_id), row])
  );
  for (const task of input.plan) {
    const persisted = persistedById.get(task.id);
    if (!persisted ||
        persisted.specialist_id !== task.specialist_id ||
        persisted.depends_on_json !== json(task.depends_on || []) ||
        persisted.input_schema_json !== json(task.input_schema) ||
        persisted.postcondition !== task.postcondition ||
        persisted.risk !== task.risk) {
      throw new MissionContractError("Persisted mission task differs from its immutable plan; workflow creation is blocked.");
    }
  }
  return { ...existing, tasks: taskRows.results };
}
const TASK_STATES = new Set(["pending", "ready", "assigned", "running", "validating", "completed", "failed", "blocked", "cancelled"]);

function parseMissionJson(value: unknown, field: string): unknown {
  if (typeof value !== "string") throw new MissionContractError(`Canonical mission ${field} is missing or malformed.`);
  try {
    return JSON.parse(value);
  } catch {
    throw new MissionContractError(`Canonical mission ${field} is not valid JSON.`);
  }
}

/**
 * Every consumer revalidates the persisted immutable contract and its task rows.
 * Task state/checkpoint/attempt counters are mutable, but they are validated
 * independently and can never rewrite the specialist, dependencies or postcondition.
 */
export async function loadCanonicalMission(db: D1DatabaseLike, missionId: string, ownerDeviceId: string): Promise<Record<string, unknown> | null> {
  if (typeof missionId !== "string" || !ID.test(missionId)) throw new MissionContractError("Mission ID is invalid.");
  if (typeof ownerDeviceId !== "string" || !/^[A-Za-z0-9._:-]{1,128}$/.test(ownerDeviceId)) throw new MissionContractError("Authenticated owner device identity is invalid.");
  const mission = await db.prepare("SELECT * FROM jarvis_missions WHERE mission_id = ? AND owner_device_id = ?").bind(missionId, ownerDeviceId).first<Record<string, unknown>>();
  if (!mission) return null;
  if (mission.mission_id !== missionId || mission.owner_device_id !== ownerDeviceId ||
      !STATES.has(String(mission.state) as MissionState) ||
      typeof mission.revision !== "number" || !Number.isSafeInteger(mission.revision) || mission.revision < 1 ||
      typeof mission.objective !== "string" || typeof mission.objective_sha256 !== "string" ||
      typeof mission.contract_sha256 !== "string" || !SHA256.test(mission.objective_sha256) || !SHA256.test(mission.contract_sha256) ||
      typeof mission.retry_budget !== "number" || !Number.isSafeInteger(mission.retry_budget)) {
    throw new MissionContractError("Canonical mission identity, state, revision or integrity metadata is malformed.");
  }

  const plan = parseMissionJson(mission.plan_json, "plan") as MissionTaskInput[];
  const capabilityRequirements = parseMissionJson(mission.capability_requirements_json, "capability requirements") as string[];
  const resourceLimits = parseMissionJson(mission.resource_limits_json, "resource limits") as MissionCreateInput["resource_limits"];
  const allowedPaths = parseMissionJson(mission.allowed_paths_json, "allowed paths") as string[];
  const contractInput: MissionCreateInput = {
    mission_id: missionId,
    objective: mission.objective,
    plan,
    capability_requirements: capabilityRequirements,
    resource_limits: resourceLimits,
    allowed_paths: allowedPaths,
    retry_budget: mission.retry_budget
  };
  try {
    validateMissionInput(contractInput);
  } catch {
    throw new MissionContractError("Canonical mission immutable contract is malformed.");
  }
  const objectiveHash = await sha256(contractInput.objective);
  const contractHash = await sha256(json({
    objective: contractInput.objective,
    plan: contractInput.plan,
    capability_requirements: contractInput.capability_requirements || [],
    resource_limits: contractInput.resource_limits,
    allowed_paths: [...new Set(contractInput.allowed_paths)],
    retry_budget: contractInput.retry_budget
  }));
  if (mission.objective_sha256 !== objectiveHash || mission.contract_sha256 !== contractHash) {
    throw new MissionContractError("Canonical mission immutable contract digest does not match persisted mission data.");
  }

  const taskRows = await db.prepare("SELECT * FROM jarvis_mission_tasks WHERE mission_id = ? ORDER BY task_id").bind(missionId).all();
  if (!Array.isArray(taskRows.results) || taskRows.results.length !== contractInput.plan.length) {
    throw new MissionContractError("Canonical mission task ledger does not match the immutable plan.");
  }
  const persistedById = new Map<string, Record<string, unknown>>();
  for (const value of taskRows.results) {
    if (!value || typeof value !== "object") throw new MissionContractError("Canonical mission task record is malformed.");
    const row = value as Record<string, unknown>;
    if (typeof row.task_id !== "string" || persistedById.has(row.task_id)) {
      throw new MissionContractError("Canonical mission task identifiers are missing or duplicated.");
    }
    persistedById.set(row.task_id, row);
  }
  for (const task of contractInput.plan) {
    const persisted = persistedById.get(task.id);
    if (!persisted ||
        persisted.specialist_id !== task.specialist_id ||
        persisted.depends_on_json !== json(task.depends_on || []) ||
        persisted.input_schema_json !== json(task.input_schema) ||
        persisted.postcondition !== task.postcondition ||
        persisted.risk !== task.risk) {
      throw new MissionContractError("Persisted mission task differs from its immutable plan; mission access is blocked.");
    }
    if (typeof persisted.state !== "string" || !TASK_STATES.has(persisted.state) ||
        typeof persisted.attempts !== "number" || !Number.isSafeInteger(persisted.attempts) ||
        persisted.attempts < 0 || persisted.attempts > contractInput.resource_limits.max_attempts) {
      throw new MissionContractError("Canonical mission task state or attempt counter is outside its allowed bounds.");
    }
  }
  return { ...mission, tasks: taskRows.results };
}
/**
 * Returns only dependency-satisfied pending tasks from an already-authorized
 * execution state. It is read-only: it cannot create attempts or dispatch work.
 */
export async function listReadyMissionTasks(
  db: D1DatabaseLike, missionId: string, ownerDeviceId: string
): Promise<Array<{ taskId: string; specialistId: string; dependsOn: string[]; postcondition: string; risk: string }>> {
  const mission = await loadCanonicalMission(db, missionId, ownerDeviceId);
  if (!mission) throw new MissionContractError("Mission not found for this authenticated owner.");
  if (!["dispatching", "running", "recovering"].includes(String(mission.state))) return [];
  if (!Array.isArray(mission.tasks)) throw new MissionContractError("Canonical mission task ledger is malformed.");
  const completed = new Set<string>();
  for (const row of mission.tasks as Array<Record<string, unknown>>) {
    if (row.state === "completed" && typeof row.task_id === "string") completed.add(row.task_id);
  }
  const ready: Array<{ taskId: string; specialistId: string; dependsOn: string[]; postcondition: string; risk: string }> = [];
  for (const row of mission.tasks as Array<Record<string, unknown>>) {
    if (row.state !== "pending" && row.state !== "ready") continue;
    if (typeof row.task_id !== "string" || !ID.test(row.task_id) ||
        typeof row.specialist_id !== "string" || !/^[a-z][a-z0-9_.-]{1,63}$/.test(row.specialist_id) ||
        typeof row.postcondition !== "string" || !["low", "medium", "high", "critical"].includes(String(row.risk))) {
      throw new MissionContractError("Canonical mission task record is malformed.");
    }
    let dependencies: unknown;
    try { dependencies = typeof row.depends_on_json === "string" ? JSON.parse(row.depends_on_json) : row.depends_on_json; }
    catch { throw new MissionContractError("Canonical mission dependency record is malformed."); }
    if (!Array.isArray(dependencies) || dependencies.some((value) => typeof value !== "string" || !ID.test(value))) {
      throw new MissionContractError("Canonical mission dependency record is malformed.");
    }
    if (dependencies.every((dependency) => completed.has(dependency))) {
      ready.push({
        taskId: row.task_id,
        specialistId: row.specialist_id,
        dependsOn: dependencies,
        postcondition: row.postcondition,
        risk: String(row.risk)
      });
    }
  }
  return ready;
}

export async function transitionCanonicalMission(
  db: D1DatabaseLike, missionId: string, ownerDeviceId: string, expectedState: MissionState, expectedRevision: number,
  nextState: MissionState, eventType: string, payload: Record<string, unknown>
): Promise<void> {
  if (typeof missionId !== "string" || !ID.test(missionId)) throw new MissionContractError("Mission ID is invalid.");
  if (typeof ownerDeviceId !== "string" || !/^[A-Za-z0-9._:-]{1,128}$/.test(ownerDeviceId)) throw new MissionContractError("Authenticated owner device identity is invalid.");
  if (!STATES.has(expectedState) || !STATES.has(nextState) || !TRANSITIONS[expectedState].includes(nextState)) throw new MissionContractError("Mission state transition is not permitted.");
  if (!Number.isInteger(expectedRevision) || expectedRevision < 1 || typeof eventType !== "string" || !/^[a-z][a-z0-9_.-]{1,95}$/.test(eventType)) throw new MissionContractError("Mission transition metadata is invalid.");
  const encodedPayload = json(payload);
  if (!payload || typeof payload !== "object" || Array.isArray(payload) || encodedPayload.length > 16_384) throw new MissionContractError("Mission checkpoint payload must be a bounded JSON object.");
  if (["host_qualification", "dispatching", "running", "validating", "completed"].includes(nextState)) {
    throw new MissionContractError(
      "Execution-state advancement is disabled until the hardware-backed approval, independent host attestation, authenticated broker, and receipt-verification adapters are connected."
    );
  }
  // Reconcile a retry after the D1 batch committed but before the Workflow step
  // checkpoint was durably recorded. A matching immutable event is the idempotency key.
  const eventSequence = expectedRevision + 1;
  const existingEvent = await db.prepare(
    "SELECT e.event_type, e.from_state, e.to_state, e.payload_json, m.state AS mission_state, m.revision AS mission_revision FROM jarvis_mission_events e JOIN jarvis_missions m ON m.mission_id = e.mission_id WHERE e.mission_id = ? AND m.owner_device_id = ? AND e.sequence = ?"
  ).bind(missionId, ownerDeviceId, eventSequence).first<Record<string, unknown>>();
  if (existingEvent) {
    if (existingEvent.event_type === eventType &&
        existingEvent.from_state === expectedState &&
        existingEvent.to_state === nextState &&
        existingEvent.payload_json === encodedPayload &&
        Number(existingEvent.mission_revision) >= eventSequence) return;
    throw new MissionContractError("Mission event sequence is already occupied by a different transition.");
  }
  const now = Date.now();
  const update = db.prepare(
    "UPDATE jarvis_missions SET state = ?, revision = revision + 1, checkpoint_json = ?, updated_at_ms = ? WHERE mission_id = ? AND owner_device_id = ? AND state = ? AND revision = ?"
  ).bind(nextState, encodedPayload, now, missionId, ownerDeviceId, expectedState, expectedRevision);
  const event = db.prepare(
    "INSERT INTO jarvis_mission_events (mission_id, sequence, event_type, from_state, to_state, payload_json, created_at_ms) SELECT ?, ?, ?, ?, ?, ?, ? WHERE EXISTS (SELECT 1 FROM jarvis_missions WHERE mission_id = ? AND owner_device_id = ? AND state = ? AND revision = ?)"
  ).bind(missionId, eventSequence, eventType, expectedState, nextState, encodedPayload, now,
    missionId, ownerDeviceId, nextState, expectedRevision + 1);
  const results = await db.batch([update, event]);
  if (!results[0]?.meta || results[0].meta.changes !== 1 || !results[1]?.meta || results[1].meta.changes !== 1) {
    throw new MissionContractError("Mission revision conflict; reload the canonical ledger before retrying.");
  }
}
export async function appendMissionAttempt(
  db: D1DatabaseLike, input: { missionId: string; ownerDeviceId: string; taskId: string; attemptId: string; dispatchId: string; fencingToken: string; leaseExpiresAtMs: number }
): Promise<void> {
  if (typeof input.missionId !== "string" || !ID.test(input.missionId) || typeof input.taskId !== "string" || !ID.test(input.taskId) ||
      typeof input.attemptId !== "string" || !ID.test(input.attemptId) || typeof input.dispatchId !== "string" || !ID.test(input.dispatchId) || !/^[a-f0-9]{64}$/.test(input.fencingToken) ||
      !Number.isSafeInteger(input.leaseExpiresAtMs) || input.leaseExpiresAtMs <= Date.now()) {
    throw new MissionContractError("Attempt identity, fencing token, or lease is invalid.");
  }
  const mission = await loadCanonicalMission(db, input.missionId, input.ownerDeviceId);
  if (!mission || !["dispatching","running","recovering"].includes(String(mission.state))) throw new MissionContractError("Mission is not in an executable state.");
  const tasks = mission.tasks as Array<Record<string, unknown>>;
  if (!Array.isArray(tasks)) throw new MissionContractError("Canonical mission task ledger is malformed.");
  const task = tasks.find((row) => row.task_id === input.taskId);
  if (!task) throw new MissionContractError("Attempt task is not part of this mission.");
  if (task.state !== "pending" && task.state !== "ready") throw new MissionContractError("Task is not claimable; duplicate or concurrent attempts are blocked.");
  if (typeof task.specialist_id !== "string" || !/^[a-z][a-z0-9_.-]{1,63}$/.test(task.specialist_id) ||
      typeof task.postcondition !== "string" || task.postcondition.trim().length < 8 ||
      task.postcondition.length > 1000 ||
      !["low", "medium", "high", "critical"].includes(String(task.risk))) {
    throw new MissionContractError("Specialist task contract is malformed; no attempt was issued.");
  }
  let dependencies: unknown;
  try { dependencies = typeof task.depends_on_json === "string" ? JSON.parse(task.depends_on_json) : task.depends_on_json; }
  catch { throw new MissionContractError("Task dependency record is malformed."); }
  if (!Array.isArray(dependencies) || dependencies.some((value) => typeof value !== "string" || !ID.test(value)) ||
      new Set(dependencies).size !== dependencies.length || dependencies.includes(input.taskId)) {
    throw new MissionContractError("Task dependency record is malformed.");
  }
  const completed = new Set(tasks.filter((row) => row.state === "completed").map((row) => row.task_id));
  if (!dependencies.every((dependency) => completed.has(dependency))) {
    throw new MissionContractError("Specialist task cannot be issued before every dependency is independently completed.");
  }
  let limits: unknown;
  try { limits = typeof mission.resource_limits_json === "string" ? JSON.parse(mission.resource_limits_json) : mission.resource_limits_json; }
  catch { throw new MissionContractError("Mission resource limits are malformed."); }
  const maxAttempts = limits && typeof limits === "object" ? (limits as Record<string, unknown>).max_attempts : null;
  const maxWallSeconds = limits && typeof limits === "object" ? (limits as Record<string, unknown>).max_wall_seconds : null;
  const attempts = Number(task.attempts);
  const now = Date.now();
  if (!Number.isInteger(maxAttempts) || Number(maxAttempts) < 1 || Number(maxAttempts) > 5 ||
      !Number.isInteger(maxWallSeconds) || Number(maxWallSeconds) < 1 || Number(maxWallSeconds) > 3600 ||
      !Number.isInteger(attempts) || attempts < 0 || attempts >= Number(maxAttempts) ||
      input.leaseExpiresAtMs > now + Number(maxWallSeconds) * 1000) {
    throw new MissionContractError("Attempt count or lease exceeds the immutable mission resource budget.");
  }
  // Bind the attempt insert to this exact update using a one-use claim marker.
  // This prevents a concurrent stale claimant from inserting a second attempt
  // after another worker has already moved the task to assigned.
  const claimMarker = json({ attempt_id: input.attemptId, dispatch_id: input.dispatchId, fencing_token: input.fencingToken });
  const update = db.prepare(
    "UPDATE jarvis_mission_tasks SET state = 'assigned', attempts = attempts + 1, checkpoint_json = ?, updated_at_ms = ? WHERE mission_id = ? AND task_id = ? AND state IN ('pending','ready') AND attempts = ?"
  ).bind(claimMarker, now, input.missionId, input.taskId, attempts);
  const insert = db.prepare(
    "INSERT INTO jarvis_mission_attempts (attempt_id, mission_id, task_id, dispatch_id, fencing_token, status, lease_expires_at_ms, created_at_ms, updated_at_ms) SELECT ?, ?, ?, ?, ?, 'issued', ?, ?, ? WHERE EXISTS (SELECT 1 FROM jarvis_mission_tasks WHERE mission_id = ? AND task_id = ? AND state = 'assigned' AND attempts = ? AND checkpoint_json = ?)"
  ).bind(input.attemptId, input.missionId, input.taskId, input.dispatchId, input.fencingToken,
    input.leaseExpiresAtMs, now, now, input.missionId, input.taskId, attempts + 1, claimMarker);
  const results = await db.batch([update, insert]);
  if (!results[0]?.meta || results[0].meta.changes !== 1 || !results[1]?.meta || results[1].meta.changes !== 1) {
    throw new MissionContractError("Attempt claim raced with another worker or could not be persisted atomically.");
  }
}
async function sha256(value: string): Promise<string> {
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(value));
  return Array.from(new Uint8Array(digest), (byte) => byte.toString(16).padStart(2, "0")).join("");
}
