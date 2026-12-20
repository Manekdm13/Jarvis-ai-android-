import test from "node:test";
import assert from "node:assert/strict";
import { validateMissionInput, MissionContractError, transitionCanonicalMission, createCanonicalMission, loadCanonicalMission, listReadyMissionTasks, appendMissionAttempt } from "../src/mission_lifecycle.ts";
import { HOST_APPROVAL_EVENT_TYPE, MissionWorkflow } from "../src/mission_workflow.ts";

const valid = {
  mission_id: "mission-acceptance-001",
  objective: "Build a verified capability and use it in a dependent specialist task.",
  plan: [
    { id: "research", specialist_id: "research.specialist", depends_on: [], input_schema: { type: "object" }, postcondition: "Research evidence contains traceable sources.", risk: "low" },
    { id: "implement", specialist_id: "coding.specialist", depends_on: ["research"], input_schema: { type: "object" }, postcondition: "Implementation passes independent validation.", risk: "medium" }
  ],
  capability_requirements: ["research.sources", "code.validation"],
  resource_limits: { max_attempts: 3, max_wall_seconds: 900, max_parallel_tasks: 2, max_output_bytes: 1000000 },
  allowed_paths: ["worker/src", "worker/test"],
  retry_budget: 2
};

async function digest(value) {
  return Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(value))),
    (byte) => byte.toString(16).padStart(2, "0")).join("");
}

async function makeStoredLedger(input = valid, missionOverrides = {}) {
  const objectiveHash = await digest(input.objective);
  const contractHash = await digest(JSON.stringify({
    objective: input.objective,
    plan: input.plan,
    capability_requirements: input.capability_requirements || [],
    resource_limits: input.resource_limits,
    allowed_paths: [...new Set(input.allowed_paths)],
    retry_budget: input.retry_budget
  }));
  return {
    mission: {
      mission_id: input.mission_id,
      owner_device_id: "redmi-owner",
      objective: input.objective,
      objective_sha256: objectiveHash,
      contract_sha256: contractHash,
      state: "created",
      revision: 1,
      plan_json: JSON.stringify(input.plan),
      capability_requirements_json: JSON.stringify(input.capability_requirements || []),
      resource_limits_json: JSON.stringify(input.resource_limits),
      allowed_paths_json: JSON.stringify([...new Set(input.allowed_paths)]),
      retry_budget: input.retry_budget,
      ...missionOverrides
    },
    tasks: input.plan.map((task) => ({
      task_id: task.id,
      specialist_id: task.specialist_id,
      depends_on_json: JSON.stringify(task.depends_on || []),
      input_schema_json: JSON.stringify(task.input_schema),
      postcondition: task.postcondition,
      risk: task.risk,
      state: "pending",
      attempts: 0
    }))
  };
}

function makeLedgerDb(ledger, stateProvider = () => ledger.mission.state) {
  return {
    prepare(sql) {
      return {
        bind() { return this; },
        async first() {
          return sql.includes("SELECT * FROM jarvis_missions")
            ? { ...ledger.mission, state: stateProvider() }
            : null;
        },
        async all() { return { results: ledger.tasks }; }
      };
    }
  };
}

test("canonical mission accepts bounded acyclic plans", () => {
  assert.doesNotThrow(() => validateMissionInput(valid));
});
test("mission rejects cyclic or missing dependencies", () => {
  const cyclic = structuredClone(valid);
  cyclic.plan[0].depends_on = ["implement"];
  assert.throws(() => validateMissionInput(cyclic), MissionContractError);
  const missing = structuredClone(valid);
  missing.plan[1].depends_on = ["missing"];
  assert.throws(() => validateMissionInput(missing), MissionContractError);
});
test("mission rejects missing string identifiers and normalized paths", () => {
  const missingMissionId = structuredClone(valid);
  delete missingMissionId.mission_id;
  assert.throws(() => validateMissionInput(missingMissionId), MissionContractError);

  const missingTaskId = structuredClone(valid);
  delete missingTaskId.plan[0].id;
  assert.throws(() => validateMissionInput(missingTaskId), MissionContractError);

  const missingSpecialist = structuredClone(valid);
  delete missingSpecialist.plan[0].specialist_id;
  assert.throws(() => validateMissionInput(missingSpecialist), MissionContractError);

  const normalizedPath = structuredClone(valid);
  normalizedPath.allowed_paths = ["worker/./src"];
  assert.throws(() => validateMissionInput(normalizedPath), MissionContractError);
});

test("mission rejects path traversal and excessive resource budgets", () => {
  const traversal = structuredClone(valid);
  traversal.allowed_paths = ["worker/../secrets"];
  assert.throws(() => validateMissionInput(traversal), MissionContractError);
  const excessive = structuredClone(valid);
  excessive.resource_limits.max_parallel_tasks = 99;
  assert.throws(() => validateMissionInput(excessive), MissionContractError);
});
test("canonical mission reads reconcile the immutable contract and every persisted task row", async () => {
  const ledger = await makeStoredLedger();
  const db = makeLedgerDb(ledger);
  const loaded = await loadCanonicalMission(db, valid.mission_id, "redmi-owner");
  assert.equal(loaded.tasks.length, valid.plan.length);

  ledger.tasks[1].specialist_id = "attacker.specialist";
  await assert.rejects(loadCanonicalMission(db, valid.mission_id, "redmi-owner"), /differs from its immutable plan/);

  const missing = await makeStoredLedger();
  missing.tasks.pop();
  await assert.rejects(loadCanonicalMission(makeLedgerDb(missing), valid.mission_id, "redmi-owner"), /does not match the immutable plan/);

  const alteredContract = await makeStoredLedger();
  alteredContract.mission.plan_json = JSON.stringify(alteredContract.tasks.map((row, index) => ({
    ...valid.plan[index],
    postcondition: "A substituted postcondition that is not in the digest."
  })));
  await assert.rejects(loadCanonicalMission(makeLedgerDb(alteredContract), valid.mission_id, "redmi-owner"), /digest does not match/);
});

test("mission reads allow bounded mutable progress but reject invalid task state and attempt counters", async () => {
  const ledger = await makeStoredLedger();
  ledger.tasks[0].state = "completed";
  ledger.tasks[0].attempts = 1;
  const loaded = await loadCanonicalMission(makeLedgerDb(ledger), valid.mission_id, "redmi-owner");
  assert.equal(loaded.tasks[0].state, "completed");

  const readyState = await makeStoredLedger();
  readyState.tasks[0].state = "ready";
  assert.equal((await loadCanonicalMission(makeLedgerDb(readyState), valid.mission_id, "redmi-owner")).tasks[0].state, "ready");

  const invalidState = await makeStoredLedger();
  invalidState.tasks[0].state = "forged-complete";
  await assert.rejects(loadCanonicalMission(makeLedgerDb(invalidState), valid.mission_id, "redmi-owner"), /state or attempt counter/);

  const excessAttempts = await makeStoredLedger();
  excessAttempts.tasks[0].attempts = valid.resource_limits.max_attempts + 1;
  await assert.rejects(loadCanonicalMission(makeLedgerDb(excessAttempts), valid.mission_id, "redmi-owner"), /state or attempt counter/);
});

test("specialist scheduler exposes only dependency-ready tasks after execution authorization", async () => {
  const ledger = await makeStoredLedger();
  ledger.tasks[0].state = "completed";
  let missionState = "awaiting_approval";
  const db = makeLedgerDb(ledger, () => missionState);
  assert.deepEqual(await listReadyMissionTasks(db, valid.mission_id, "redmi-owner"), []);
  missionState = "running";
  assert.deepEqual(await listReadyMissionTasks(db, valid.mission_id, "redmi-owner"), [
    { taskId: "implement", specialistId: "coding.specialist", dependsOn: ["research"], postcondition: "Implementation passes independent validation.", risk: "medium" }
  ]);
  ledger.tasks[1].depends_on_json = "{";
  await assert.rejects(listReadyMissionTasks(db, valid.mission_id, "redmi-owner"), /differs from its immutable plan/);
});

test("attempt issuance enforces completed dependencies, bounded retries and atomic task claim", async () => {
  const input = structuredClone(valid);
  input.resource_limits = { ...input.resource_limits, max_attempts: 2, max_wall_seconds: 60 };
  const ledger = await makeStoredLedger(input, { state: "running", revision: 5 });
  const tasks = ledger.tasks;
  const statements = [];
  const db = {
    prepare(sql) {
      return {
        sql, values: [],
        bind(...values) { this.values = values; statements.push(this); return this; },
        async first() {
          return this.sql.includes("SELECT * FROM jarvis_missions") ? ledger.mission : null;
        },
        async all() { return { results: tasks }; }
      };
    },
    async batch(items) {
      const update = items[0], insert = items[1];
      if (update.sql.startsWith("UPDATE jarvis_mission_tasks")) {
        const row = tasks.find((item) => item.task_id === update.values[3]);
        if (row && (row.state === "pending" || row.state === "ready") && row.attempts === update.values[4]) {
          row.state = "assigned"; row.attempts += 1; row.checkpoint_json = update.values[0];
          const markerMatches = insert.values[11] === row.checkpoint_json;
          return [{ success: true, meta: { changes: 1 } }, { success: true, meta: { changes: markerMatches ? 1 : 0 } }];
        }
      }
      return [{ success: true, meta: { changes: 0 } }, { success: true, meta: { changes: 0 } }];
    }
  };
  await assert.rejects(
    appendMissionAttempt(db, { missionId: valid.mission_id, ownerDeviceId: "redmi-owner", taskId: "implement",
      attemptId: "attempt-blocked", dispatchId: "dispatch-blocked", fencingToken: "a".repeat(64),
      leaseExpiresAtMs: Date.now() + 10_000 }),
    /every dependency/
  );
  tasks[0].state = "completed";
  tasks[1].attempts = 2;
  await assert.rejects(
    appendMissionAttempt(db, { missionId: valid.mission_id, ownerDeviceId: "redmi-owner", taskId: "implement",
      attemptId: "attempt-exhausted", dispatchId: "dispatch-exhausted", fencingToken: "d".repeat(64),
      leaseExpiresAtMs: Date.now() + 10_000 }),
    /Attempt count or lease/
  );
  tasks[1].attempts = 0;
  await assert.rejects(
    appendMissionAttempt(db, { missionId: valid.mission_id, ownerDeviceId: "redmi-owner", taskId: "implement",
      attemptId: "attempt-long-lease", dispatchId: "dispatch-long-lease", fencingToken: "e".repeat(64),
      leaseExpiresAtMs: Date.now() + 61_000 }),
    /Attempt count or lease/
  );
  await appendMissionAttempt(db, { missionId: valid.mission_id, ownerDeviceId: "redmi-owner", taskId: "implement",
    attemptId: "attempt-1", dispatchId: "dispatch-1", fencingToken: "b".repeat(64),
    leaseExpiresAtMs: Date.now() + 10_000 });
  assert.equal(tasks[1].state, "assigned");
  assert.equal(tasks[1].attempts, 1);
  await assert.rejects(
    appendMissionAttempt(db, { missionId: valid.mission_id, ownerDeviceId: "redmi-owner", taskId: "implement",
      attemptId: "attempt-2", dispatchId: "dispatch-2", fencingToken: "c".repeat(64),
      leaseExpiresAtMs: Date.now() + 10_000 }),
    /not claimable/
  );
});

test("completion cannot be declared without independently verified receipt and artifact evidence", async () => {
  const db = { prepare() { return { bind() { return this; } }; }, async batch() { return []; } };
  await assert.rejects(
    transitionCanonicalMission(db, valid.mission_id, "redmi-owner", "validating", 3, "completed", "mission.completed", { verified: true }),
    MissionContractError
  );
});
test("terminal states cannot be reopened and transitions are guarded", async () => {
  const db = { prepare() { return { bind() { return this; } }; }, async batch() { return []; } };
  await assert.rejects(
    transitionCanonicalMission(db, valid.mission_id, "redmi-owner", "completed", 3, "running", "mission.reopen", {}),
    MissionContractError
  );
});

test("mission persistence is owner-scoped and binds immutable contract identity", async () => {
  const calls = [];
  const db = {
    prepare(sql) {
      return {
        sql, values: [],
        bind(...values) { this.values = values; calls.push({ sql, values }); return this; },
        async first() {
          if (sql.includes("SELECT * FROM jarvis_missions")) {
            return { mission_id: valid.mission_id, owner_device_id: "redmi-owner", objective_sha256: "x", contract_sha256: "y", state: "created", revision: 1 };
          }
          return null;
        },
        async all() { return { results: [] }; },
        async run() { return { success: true, meta: { changes: 1 } }; }
      };
    },
    async batch(statements) { calls.push({ batch: statements.length }); return statements.map(() => ({ success: true, meta: { changes: 1 } })); }
  };
  await assert.rejects(createCanonicalMission(db, valid, ""), MissionContractError);
  const created = await createCanonicalMission(db, valid, "redmi-owner").catch(() => null);
  assert.equal(created, null);
  assert.ok(calls.some((call) => call.sql?.includes("owner_device_id") && call.sql.includes("contract_sha256")));
});
test("mission status query scopes the read to the authenticated owner", async () => {
  let bound;
  const db = {
    prepare(sql) {
      return {
        bind(...values) { bound = { sql, values }; return this; },
        async first() { return null; },
        async all() { return { results: [] }; }
      };
    }
  };
  assert.equal(await loadCanonicalMission(db, valid.mission_id, "other-device"), null);
  assert.deepEqual(bound.values, [valid.mission_id, "other-device"]);
  assert.match(bound.sql, /owner_device_id/);
});
test("host qualification cannot be asserted without independent attestation and fresh approval", async () => {
  const db = { prepare() { return { bind() { return this; } }; }, async batch() { return []; } };
  await assert.rejects(
    transitionCanonicalMission(db, valid.mission_id, "redmi-owner", "awaiting_approval", 4, "host_qualification", "host.qualified", { host_qualified: true }),
    MissionContractError
  );
});

test("syntactically complete receipt claims cannot promote a mission without a trusted verifier", async () => {
  const db = { prepare() { return { bind() { return this; } }; }, async batch() { return []; } };
  await assert.rejects(
    transitionCanonicalMission(db, valid.mission_id, "redmi-owner", "validating", 9, "completed", "mission.completed", {
      verified: true,
      attempt_id: "attempt-1",
      receipt_sha256: "a".repeat(64),
      artifact_sha256: "b".repeat(64),
      independent_verification_id: "observer-attestation-1"
    }),
    /adapters are connected/
  );
});
test("host and execution states remain fail-closed until trusted adapters exist", async () => {
  const db = { prepare() { return { bind() { return this; } }; }, async batch() { return []; } };
  for (const [from, to] of [
    ["awaiting_approval", "host_qualification"],
    ["host_qualification", "dispatching"],
    ["dispatching", "running"],
    ["running", "validating"]
  ]) {
    await assert.rejects(
      transitionCanonicalMission(db, valid.mission_id, "redmi-owner", from, 10, to, "mission.gated", {}),
      /adapters are connected/
    );
  }
});

test("mission transitions are scoped to the authenticated owner in both ledger writes", async () => {
  const statements = [];
  const db = {
    prepare(sql) {
      return {
        bind(...values) { statements.push({ sql, values }); return this; },
        async first() { return null; }
      };
    },
    async batch(items) {
      return items.map(() => ({ success: true, meta: { changes: 1 } }));
    }
  };
  await transitionCanonicalMission(db, valid.mission_id, "redmi-owner", "planning", 2, "awaiting_approval", "workflow.approval.required", { execution_enabled: false });
  const lookup = statements.find((statement) => statement.sql.includes("FROM jarvis_mission_events"));
  const update = statements.find((statement) => statement.sql.startsWith("UPDATE jarvis_missions"));
  const event = statements.find((statement) => statement.sql.startsWith("INSERT INTO jarvis_mission_events"));
  assert.ok(lookup && update && event, "transition must query the idempotency key and issue both owner-scoped ledger writes");
  assert.match(lookup.sql, /e\.mission_id = \? AND m\.owner_device_id = \? AND e\.sequence = \?/);
  assert.deepEqual(lookup.values, [valid.mission_id, "redmi-owner", 3]);
  assert.match(update.sql, /mission_id = \? AND owner_device_id = \? AND state = \? AND revision = \?/);
  assert.deepEqual(update.values.slice(-4), [valid.mission_id, "redmi-owner", "planning", 2]);
  assert.match(event.sql, /owner_device_id = \?/);
  assert.deepEqual(event.values.slice(-4), [valid.mission_id, "redmi-owner", "awaiting_approval", 3]);
});


test("durable workflow reaches owner approval and remains fail-closed without host attestation", async () => {
  let state = "created";
  let revision = 1;
  const ledger = await makeStoredLedger();
  const db = {
    prepare(sql) {
      return {
        sql,
        values: [],
        bind(...values) { this.values = values; return this; },
        async first() {
          if (sql.includes("SELECT e.event_type")) return null;
          if (sql.includes("SELECT * FROM jarvis_missions")) {
            return { ...ledger.mission, state, revision };
          }
          return null;
        },
        async all() { return { results: ledger.tasks }; }
      };
    },
    async batch(statements) {
      const update = statements.find((statement) => statement.sql.startsWith("UPDATE jarvis_missions"));
      assert.ok(update, "state transition must issue a canonical mission update");
      state = update.values[0];
      revision += 1;
      return statements.map(() => ({ success: true, meta: { changes: 1 } }));
    }
  };
  const stepNames = [];
  const serializedCheckpoints = [];
  const step = {
    async do(name, optionsOrCallback, maybeCallback) {
      const callback = typeof optionsOrCallback === "function" ? optionsOrCallback : maybeCallback;
      stepNames.push(name);
      const result = await callback({});
      if (name === "mission.load-canonical-ledger.v1" ||
          name === "mission.read-planning-checkpoint.v1" ||
          name === "mission.recheck-host-qualification.v1") {
        serializedCheckpoints.push(typeof result);
      }
      return result;
    },
    async waitForEvent(name, options) {
      stepNames.push(name);
      assert.equal(options.type, HOST_APPROVAL_EVENT_TYPE);
      return { payload: { approval: "untrusted-event" } };
    }
  };
  const workflow = new MissionWorkflow({ DEVICE_DB: db }, {});
  const result = await workflow.run(
    { payload: { missionId: valid.mission_id, ownerDeviceId: "redmi-owner" } },
    step
  );
  assert.deepEqual(serializedCheckpoints, ["string", "string", "string"]);
  assert.equal(state, "awaiting_approval");
  assert.equal(revision, 3);
  assert.equal(result.state, "awaiting_approval");
  assert.equal(result.blocked, true);
  assert.match(result.reason, /independent host verifier/);
  assert.ok(stepNames.includes("mission.wait-for-host-qualified-approval.v1"));
  assert.equal(stepNames.some((name) => name.includes("dispatch")), false);
});

test("Cloudflare approval event type uses only supported event-type characters", () => {
  assert.match(HOST_APPROVAL_EVENT_TYPE, /^[A-Za-z0-9_-]{1,100}$/);
});

test("mission transition retries reconcile an already committed matching event", async () => {
  let batches = 0;
  const payload = { execution_enabled: false };
  const encoded = JSON.stringify(payload);
  const db = {
    prepare(sql) {
      return {
        bind(...values) {
          this.values = values;
          this.sql = sql;
          return this;
        },
        async first() {
          if (this.sql.includes("FROM jarvis_mission_events")) {
            return {
              event_type: "workflow.approval.required",
              from_state: "planning",
              to_state: "awaiting_approval",
              payload_json: encoded,
              mission_state: "awaiting_approval",
              mission_revision: 3
            };
          }
          return null;
        }
      };
    },
    async batch() {
      batches += 1;
      return [];
    }
  };
  await transitionCanonicalMission(db, valid.mission_id, "redmi-owner", "planning", 2,
    "awaiting_approval", "workflow.approval.required", payload);
  assert.equal(batches, 0);
});
test("mission transition retry rejects a conflicting event at the same revision", async () => {
  const db = {
    prepare(sql) {
      return {
        bind() { this.sql = sql; return this; },
        async first() {
          return this.sql.includes("FROM jarvis_mission_events")
            ? { event_type: "other.event", from_state: "planning", to_state: "awaiting_approval",
                payload_json: "{}", mission_revision: 3 }
            : null;
        }
      };
    },
    async batch() { throw new Error("must not mutate"); }
  };
  await assert.rejects(
    transitionCanonicalMission(db, valid.mission_id, "redmi-owner", "planning", 2,
      "awaiting_approval", "workflow.approval.required", { execution_enabled: false }),
    /already occupied/
  );
});


test("mission creation rejects a persisted task ledger that diverges from the immutable plan", async () => {
  const digest = async (value) => Array.from(new Uint8Array(
    await crypto.subtle.digest("SHA-256", new TextEncoder().encode(value))
  ), (byte) => byte.toString(16).padStart(2, "0")).join("");
  const objectiveHash = await digest(valid.objective);
  const contractHash = await digest(JSON.stringify({
    objective: valid.objective,
    plan: valid.plan,
    capability_requirements: valid.capability_requirements,
    resource_limits: valid.resource_limits,
    allowed_paths: [...new Set(valid.allowed_paths)],
    retry_budget: valid.retry_budget
  }));
  const persistedTasks = valid.plan.map((task) => ({
    task_id: task.id,
    specialist_id: task.specialist_id,
    depends_on_json: JSON.stringify(task.depends_on || []),
    input_schema_json: JSON.stringify(task.input_schema),
    postcondition: task.postcondition,
    risk: task.risk,
    state: "pending",
    attempts: 0
  }));
  const makeDb = (rows) => ({
    prepare(sql) {
      return {
        sql,
        bind() { return this; },
        async first() {
          return sql.includes("SELECT * FROM jarvis_missions")
            ? {
                mission_id: valid.mission_id,
                owner_device_id: "redmi-owner",
                objective_sha256: objectiveHash,
                contract_sha256: contractHash,
                state: "created",
                revision: 1
              }
            : null;
        },
        async all() { return { results: rows }; }
      };
    },
    async batch(statements) {
      return statements.map(() => ({ success: true, meta: { changes: 1 } }));
    }
  });

  const accepted = await createCanonicalMission(makeDb(structuredClone(persistedTasks)), valid, "redmi-owner");
  assert.equal(accepted.tasks.length, valid.plan.length);

  const tampered = structuredClone(persistedTasks);
  tampered[1].postcondition = "Unrelated completion claim.";
  await assert.rejects(
    createCanonicalMission(makeDb(tampered), valid, "redmi-owner"),
    /differs from its immutable plan/
  );

  await assert.rejects(
    createCanonicalMission(makeDb(persistedTasks.slice(0, 1)), valid, "redmi-owner"),
    /does not match the immutable plan/
  );
});
