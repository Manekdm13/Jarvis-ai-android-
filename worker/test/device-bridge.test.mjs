import test from "node:test";
import assert from "node:assert/strict";
import worker from "../src/index.ts";

const masterToken = "jarvis-bootstrap-test-token-".padEnd(48, "m");
const deviceToken = "device-bridge-test-token-".padEnd(48, "x");
const deviceTokenHash = "a34604b3c5f619a3f6a515cc2a0857967e7bc042fb4fa544a164963f08b735c9";
function mockDb() {
  const calls = [];
  return {
    calls,
    prepare(sql) {
      return {
        bind(...values) {
          return {
            run: async () => { calls.push({ sql, values }); return { success: true }; },
            first: async () => {
              calls.push({ sql, values });
              if (sql.includes("SELECT token_hash, revoked_at FROM devices")) {
                return values[0] === "redmi-termux"
                  ? { token_hash: deviceTokenHash, revoked_at: null } : null;
              }
              if (sql.includes("UPDATE device_tasks SET status = 'claimed'")) return null;
              if (sql.includes("UPDATE device_tasks SET claimed_at = ?")) return { id: values[1], claimed_at: values[0] };
              if (sql.includes("UPDATE device_tasks SET status = ?")) return { id: values[3], status: values[0] };
              return { device_id: "redmi-termux", name: "Redmi Termux" };
            },
            all: async () => ({ results: [{ event_type: "heartbeat" }] }),
          };
        },
      };
    },
  };
}
function env(extra = {}) {
  return { JARVIS_DEVICE_TOKEN: masterToken, DEVICE_DB: mockDb(), ...extra };
}
function req(path, body, token = deviceToken) {
  return new Request("https://jarvis.example" + path, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...(token ? { Authorization: "Bearer " + token } : {}) },
    body: JSON.stringify(body),
  });
}

test("device heartbeat rejects missing or incorrect credentials", async () => {
  const db = mockDb();
  const res = await worker.fetch(req("/v1/device/heartbeat", { device_id: "redmi-termux" }, "wrong"), env({ DEVICE_DB: db }));
  assert.equal(res.status, 401);
  assert.equal(db.calls.some((call) => call.sql.includes("INSERT INTO devices")), false);
});

test("device heartbeat records device metadata without storing the bearer token", async () => {
  const db = mockDb();
  const res = await worker.fetch(req("/v1/device/heartbeat", {
    device_id: "redmi-termux", name: "Redmi Note 13", agent_version: "0.1.0",
    branch: "feature/jarvis-3-0-21-sections", commit: "abc123", device_token: deviceToken,
  }, masterToken), env({ DEVICE_DB: db }));
  const data = await res.json();
  assert.equal(res.status, 200);
  assert.equal(data.ok, true);
  assert.equal(data.device_id, "redmi-termux");
  assert.equal(db.calls.length, 3);
  assert.match(db.calls[0].sql, /SELECT revoked_at FROM devices/);
  assert.match(db.calls[1].sql, /INSERT INTO devices/);
  assert.match(db.calls[1].sql, /CASE WHEN \? = 1 THEN excluded\.token_hash/);
  assert.equal(db.calls[1].values[2], deviceTokenHash);
  assert.equal(db.calls[1].values[5], 1);
  assert.match(db.calls[2].sql, /INSERT INTO task_events/);
  assert.equal(JSON.stringify(db.calls).includes(deviceToken), false);
  assert.equal(JSON.stringify(db.calls).includes(masterToken), false);
});

test("bootstrap enrollment cannot reactivate a revoked device", async () => {
  const calls = [];
  const db = {
    calls,
    prepare(sql) {
      return { bind(...values) { return {
        run: async () => { calls.push({ sql, values }); return { success: true }; },
        first: async () => {
          calls.push({ sql, values });
          if (sql.includes("SELECT revoked_at FROM devices")) {
            return { revoked_at: "2026-12-01T00:00:00.000Z" };
          }
          return null;
        },
      }; } };
    },
  };
  const response = await worker.fetch(req(" /v1/device/heartbeat".trim(), {
    device_id: "revoked-device", device_token: deviceToken,
  }, masterToken), env({ DEVICE_DB: db }));
  assert.equal(response.status, 403);
  assert.equal(calls.some((call) => call.sql.includes("INSERT INTO devices")), false);
});

test("device events accept only the fixed event vocabulary", async () => {
  const db = mockDb();
  const blocked = await worker.fetch(req("/v1/device/event", {
    device_id: "redmi-termux", event_type: "run_arbitrary_shell",
  }), env({ DEVICE_DB: db }));
  assert.equal(blocked.status, 400);
  assert.equal(db.calls.some((call) => call.sql.includes("INSERT INTO task_events")), false);
  for (const eventType of ["task_finished", "self_improvement_progress",
    "self_improvement_completed", "self_improvement_blocked"]) {
    const accepted = await worker.fetch(req("/v1/device/event", {
      device_id: "redmi-termux", event_type: eventType, task_id: "mission-123",
      details: { status: "running", phase: "validation" },
    }), env({ DEVICE_DB: db }));
    assert.equal(accepted.status, 200, eventType + " should be accepted");
  }
  assert.equal(db.calls.filter((call) => call.sql.includes("INSERT INTO task_events") || call.sql.includes("UPDATE devices")).length, 8);
});

test("device status returns device and recent audit events only to authenticated clients", async () => {
  const db = mockDb();
  const res = await worker.fetch(new Request("https://jarvis.example/v1/device/status?device_id=redmi-termux", {
    headers: { Authorization: "Bearer " + deviceToken },
  }), env({ DEVICE_DB: db }));
  const data = await res.json();
  assert.equal(res.status, 200);
  assert.equal(data.device.device_id, "redmi-termux");
  assert.equal(data.events[0].event_type, "heartbeat");
});

test("task queue rejects non-allowlisted actions and queues safe tasks for a device", async () => {
  const db = mockDb();
  const denied = await worker.fetch(req("/v1/device/tasks", {
    device_id: "redmi-termux", action: "arbitrary_shell", payload: { command: "id" },
  }, masterToken), env({ DEVICE_DB: db }));
  assert.equal(denied.status, 400);
  assert.equal(db.calls.some((call) => call.sql.includes("INSERT INTO device_tasks")), false);

  const deviceCannotEnqueue = await worker.fetch(req("/v1/device/tasks", {
    device_id: "redmi-termux", action: "worker_tests",
  }), env({ DEVICE_DB: mockDb() }));
  assert.equal(deviceCannotEnqueue.status, 401);

  const accepted = await worker.fetch(req("/v1/device/tasks", {
    device_id: "redmi-termux", action: "worker_tests", payload: { suite: "worker" },
  }, masterToken), env({ DEVICE_DB: db }));
  const data = await accepted.json();
  assert.equal(accepted.status, 201);
  assert.equal(data.ok, true);
  assert.equal(data.status, "queued");
  assert.ok(data.task_id);
  const insert = db.calls.find((call) => call.sql.includes("INSERT INTO device_tasks"));
  assert.ok(insert);
  assert.equal(insert.values[1], "redmi-termux");
  assert.equal(insert.values[2], "worker_tests");

  const inspectDb = mockDb();
  const inspect = await worker.fetch(req("/v1/device/tasks", {
    device_id: "redmi-termux", action: "repo_inspect",
  }, masterToken), env({ DEVICE_DB: inspectDb }));
  const inspectData = await inspect.json();
  assert.equal(inspect.status, 201);
  assert.equal(inspectData.status, "queued");
  const inspectInsert = inspectDb.calls.find((call) => call.sql.includes("INSERT INTO device_tasks"));
  assert.equal(inspectInsert.values[2], "repo_inspect");

  const readDb = mockDb();
  const read = await worker.fetch(req("/v1/device/tasks", {
    device_id: "redmi-termux", action: "repo_read_file",
    payload: { path: "app/src/main/AndroidManifest.xml" },
  }, masterToken), env({ DEVICE_DB: readDb }));
  const readData = await read.json();
  assert.equal(read.status, 201);
  assert.equal(readData.status, "queued");
  const readInsert = readDb.calls.find((call) => call.sql.includes("INSERT INTO device_tasks"));
  assert.equal(readInsert.values[2], "repo_read_file");
  assert.equal(readInsert.values[3], JSON.stringify({ path: "app/src/main/AndroidManifest.xml" }));
});

test("self-improvement queue requires an approved bounded mission and fixed operations", async () => {
  const now = Date.now();
  const mission = {
    id: "mission-123",
    approved_by_user: true,
    created_at_ms: now - 1000,
    expires_at_ms: now + 60 * 60 * 1000,
    max_changed_files: 5,
    max_build_minutes: 30,
    allowed_paths: ["app/src/main", "worker/src"],
  };

  const deniedDb = mockDb();
  const denied = await worker.fetch(req("/v1/device/tasks", {
    device_id: "redmi-termux",
    action: "self_improvement_workspace",
    payload: { operation: "apply", mission: { ...mission, approved_by_user: false }, patch: "diff --git ..." },
  }, masterToken), env({ DEVICE_DB: deniedDb }));
  assert.equal(denied.status, 400);
  assert.equal(deniedDb.calls.some((call) => call.sql.includes("INSERT INTO device_tasks")), false);

  const traversalDb = mockDb();
  const traversal = await worker.fetch(req("/v1/device/tasks", {
    device_id: "redmi-termux",
    action: "self_improvement_workspace",
    payload: {
      operation: "inspect",
      mission: { ...mission, allowed_paths: ["app/../secrets"] },
      base_revision: "a".repeat(40),
    },
  }, masterToken), env({ DEVICE_DB: traversalDb }));
  assert.equal(traversal.status, 400);
  assert.equal(traversalDb.calls.some((call) => call.sql.includes("INSERT INTO device_tasks")), false);

  const invalidCheckDb = mockDb();
  const invalidCheck = await worker.fetch(req("/v1/device/tasks", {
    device_id: "redmi-termux",
    action: "self_improvement_workspace",
    payload: { operation: "validate", mission, checks: ["arbitrary_shell"] },
  }, masterToken), env({ DEVICE_DB: invalidCheckDb }));
  assert.equal(invalidCheck.status, 400);
  assert.equal(invalidCheckDb.calls.some((call) => call.sql.includes("INSERT INTO device_tasks")), false);

  const pythonValidationDb = mockDb();
  const pythonValidation = await worker.fetch(req("/v1/device/tasks", {
    device_id: "redmi-termux",
    action: "self_improvement_workspace",
    payload: { operation: "validate", mission, checks: ["python_tests"] },
  }, masterToken), env({ DEVICE_DB: pythonValidationDb }));
  assert.equal(pythonValidation.status, 201);
  assert.equal(
    pythonValidationDb.calls.some((call) =>
      call.sql.includes("INSERT INTO device_tasks") &&
      call.values[3] === JSON.stringify({ operation: "validate", mission, checks: ["python_tests"] })
    ),
    true,
  );

  const acceptedDb = mockDb();
  const accepted = await worker.fetch(req("/v1/device/tasks", {
    device_id: "redmi-termux",
    action: "self_improvement_workspace",
    payload: {
      operation: "autonomous",
      mission,
      base_revision: "b".repeat(40),
    },
  }, masterToken), env({ DEVICE_DB: acceptedDb }));
  const data = await accepted.json();
  assert.equal(accepted.status, 201);
  assert.equal(data.status, "queued");
  const insert = acceptedDb.calls.find((call) => call.sql.includes("INSERT INTO device_tasks"));
  assert.equal(insert.values[2], "self_improvement_workspace");
  assert.deepEqual(JSON.parse(insert.values[3]), {
    operation: "autonomous",
    mission,
    base_revision: "b".repeat(40),
  });

  const startDb = mockDb();
  const start = await worker.fetch(req("/v1/device/tasks", {
    device_id: "redmi-termux",
    action: "self_improvement_workspace",
    payload: { operation: "start_or_resume_mission", mission, max_tasks: 2 },
  }, masterToken), env({ DEVICE_DB: startDb }));
  assert.equal(start.status, 201);
  const startInsert = startDb.calls.find((call) => call.sql.includes("INSERT INTO device_tasks"));
  assert.deepEqual(JSON.parse(startInsert.values[3]), {
    operation: "start_or_resume_mission",
    mission,
    max_tasks: 2,
  });

  const invalidBatchDb = mockDb();
  const invalidBatch = await worker.fetch(req("/v1/device/tasks", {
    device_id: "redmi-termux",
    action: "self_improvement_workspace",
    payload: { operation: "start_or_resume_mission", mission, max_tasks: 5 },
  }, masterToken), env({ DEVICE_DB: invalidBatchDb }));
  assert.equal(invalidBatch.status, 400);
  assert.equal(invalidBatchDb.calls.some((call) => call.sql.includes("INSERT INTO device_tasks")), false);

  const projectMission = { ...mission, allowed_paths: ["projects"] };
  const projectDb = mockDb();
  const project = await worker.fetch(req("/v1/device/tasks", {
    device_id: "redmi-termux",
    action: "self_improvement_workspace",
    payload: { operation: "start_or_resume_mission", mission: projectMission, max_tasks: 1 },
  }, masterToken), env({ DEVICE_DB: projectDb }));
  assert.equal(project.status, 201);

  for (const operation of ["plan_specialists", "execute_next_task", "run_mission"]) {
    const operationDb = mockDb();
    const response = await worker.fetch(req("/v1/device/tasks", {
      device_id: "redmi-termux",
      action: "self_improvement_workspace",
      payload: { operation, mission, ...(operation === "run_mission" ? { max_tasks: 2 } : {}) },
    }, masterToken), env({ DEVICE_DB: operationDb }));
    assert.equal(response.status, 201, operation);
  }

  const developerMission = { ...mission, allowed_paths: ["developer_workspace"] };
  for (const operation of ["developer_create", "developer_inspect"]) {
    const operationDb = mockDb();
    const response = await worker.fetch(req("/v1/device/tasks", {
      device_id: "redmi-termux",
      action: "self_improvement_workspace",
      payload: { operation, mission: developerMission },
    }, masterToken), env({ DEVICE_DB: operationDb }));
    assert.equal(response.status, 201, operation);
  }

  const developerWriteDb = mockDb();
  const developerWrite = await worker.fetch(req("/v1/device/tasks", {
    device_id: "redmi-termux",
    action: "self_improvement_workspace",
    payload: { operation: "developer_write", mission: developerMission, files: { "index.html": "<main><h1>Draft</h1></main>" } },
  }, masterToken), env({ DEVICE_DB: developerWriteDb }));
  assert.equal(developerWrite.status, 201);

  const developerBudgetDb = mockDb();
  const developerBudget = await worker.fetch(req("/v1/device/tasks", {
    device_id: "redmi-termux",
    action: "self_improvement_workspace",
    payload: { operation: "developer_write", mission: { ...developerMission, max_changed_files: 1 },
      files: { "index.html": "one", "styles.css": "two" } },
  }, masterToken), env({ DEVICE_DB: developerBudgetDb }));
  assert.equal(developerBudget.status, 400);
  assert.equal(developerBudgetDb.calls.some((call) => call.sql.includes("INSERT INTO device_tasks")), false);

  const developerTraversalDb = mockDb();
  const developerTraversal = await worker.fetch(req("/v1/device/tasks", {
    device_id: "redmi-termux",
    action: "self_improvement_workspace",
    payload: { operation: "developer_write", mission: developerMission, files: { "../escape.txt": "no" } },
  }, masterToken), env({ DEVICE_DB: developerTraversalDb }));
  assert.equal(developerTraversal.status, 400);
  assert.equal(developerTraversalDb.calls.some((call) => call.sql.includes("INSERT INTO device_tasks")), false);

  const developerValidateDb = mockDb();
  const developerValidate = await worker.fetch(req("/v1/device/tasks", {
    device_id: "redmi-termux",
    action: "self_improvement_workspace",
    payload: { operation: "developer_validate", mission: developerMission, checks: ["node_test"] },
  }, masterToken), env({ DEVICE_DB: developerValidateDb }));
  assert.equal(developerValidate.status, 201);

  const developerInvalidCheckDb = mockDb();
  const developerInvalidCheck = await worker.fetch(req("/v1/device/tasks", {
    device_id: "redmi-termux",
    action: "self_improvement_workspace",
    payload: { operation: "developer_validate", mission: developerMission, checks: ["sh -c id"] },
  }, masterToken), env({ DEVICE_DB: developerInvalidCheckDb }));
  assert.equal(developerInvalidCheck.status, 400);
  assert.equal(developerInvalidCheckDb.calls.some((call) => call.sql.includes("INSERT INTO device_tasks")), false);

  const disallowedPrefixDb = mockDb();
  const disallowedPrefix = await worker.fetch(req("/v1/device/tasks", {
    device_id: "redmi-termux",
    action: "self_improvement_workspace",
    payload: { operation: "start_or_resume_mission", mission: { ...developerMission, allowed_paths: ["etc"] } },
  }, masterToken), env({ DEVICE_DB: disallowedPrefixDb }));
  assert.equal(disallowedPrefix.status, 400);
  assert.equal(disallowedPrefixDb.calls.some((call) => call.sql.includes("INSERT INTO device_tasks")), false);

  const pauseDb = mockDb();
  const pause = await worker.fetch(req("/v1/device/tasks", {
    device_id: "redmi-termux",
    action: "self_improvement_workspace",
    payload: { operation: "pause_mission", mission: { id: "mission-123" } },
  }, masterToken), env({ DEVICE_DB: pauseDb }));
  assert.equal(pause.status, 201);
  const pauseInsert = pauseDb.calls.find((call) => call.sql.includes("INSERT INTO device_tasks"));
  assert.deepEqual(JSON.parse(pauseInsert.values[3]), {
    operation: "pause_mission",
    mission: { id: "mission-123" },
  });

  const invalidPauseDb = mockDb();
  const invalidPause = await worker.fetch(req("/v1/device/tasks", {
    device_id: "redmi-termux",
    action: "self_improvement_workspace",
    payload: { operation: "pause_mission", mission: {} },
  }, masterToken), env({ DEVICE_DB: invalidPauseDb }));
  assert.equal(invalidPause.status, 400);
  assert.equal(invalidPauseDb.calls.some((call) => call.sql.includes("INSERT INTO device_tasks")), false);
});

test("a device credential cannot claim another device's tasks", async () => {
  const response = await worker.fetch(new Request(
    "https://jarvis.example/v1/device/tasks/next?device_id=another-device",
    { headers: { Authorization: "Bearer " + deviceToken } },
  ), env());
  assert.equal(response.status, 401);
});

test("task claim is authenticated and uses a single atomic queued-to-claimed update", async () => {
  const db = mockDb();
  const unauthorized = await worker.fetch(new Request(
    "https://jarvis.example/v1/device/tasks/next?device_id=redmi-termux"
  ), env({ DEVICE_DB: db }));
  assert.equal(unauthorized.status, 401);

  const bootstrapCannotImpersonateADevice = await worker.fetch(new Request(
    "https://jarvis.example/v1/device/tasks/next?device_id=redmi-termux",
    { headers: { Authorization: "Bearer " + masterToken } },
  ), env({ DEVICE_DB: mockDb() }));
  assert.equal(bootstrapCannotImpersonateADevice.status, 401);

  const claimed = await worker.fetch(new Request(
    "https://jarvis.example/v1/device/tasks/next?device_id=redmi-termux",
    { headers: { Authorization: "Bearer " + deviceToken } },
  ), env({ DEVICE_DB: db }));
  const data = await claimed.json();
  assert.equal(claimed.status, 200);
  assert.equal(data.ok, true);
  assert.equal(data.task, null);
  const claimCall = db.calls.find((call) => call.sql.includes("UPDATE device_tasks SET status = 'claimed'"));
  assert.ok(claimCall);
  assert.match(claimCall.sql, /status = 'queued'/);
  assert.ok(claimCall.sql.includes("status = 'claimed' AND claimed_at <= ?"));
  assert.equal(claimCall.values[1].length, 36);
  assert.ok(claimCall.sql.includes("claim_token = ?"));
});


test("task lease renewal extends only the current authenticated device claim", async () => {
  const db = mockDb();
  const claimToken = "claim-token-123456789012345678901234";
  const unauthorized = await worker.fetch(req("/v1/device/tasks/renew", {
    device_id: "redmi-termux", task_id: "task-1", claim_token: claimToken,
  }, "wrong"), env({ DEVICE_DB: db }));
  assert.equal(unauthorized.status, 401);
  assert.equal(db.calls.some((call) => call.sql.includes("UPDATE device_tasks SET claimed_at = ?")), false);

  const invalid = await worker.fetch(req("/v1/device/tasks/renew", {
    device_id: "redmi-termux", task_id: "task-1", claim_token: "short",
  }), env({ DEVICE_DB: db }));
  assert.equal(invalid.status, 400);

  const renewed = await worker.fetch(req("/v1/device/tasks/renew", {
    device_id: "redmi-termux", task_id: "task-1", claim_token: claimToken,
  }), env({ DEVICE_DB: db }));
  const data = await renewed.json();
  assert.equal(renewed.status, 200);
  assert.equal(data.ok, true);
  assert.equal(data.task_id, "task-1");
  assert.ok(data.renewed_at);
  const update = db.calls.find((call) => call.sql.includes("UPDATE device_tasks SET claimed_at = ?"));
  assert.match(update.sql, /status = 'claimed' AND claim_token = \? AND claimed_at > \? RETURNING/);
  assert.deepEqual(update.values.slice(1, 4), ["task-1", "redmi-termux", claimToken]);
  const cutoff = Date.parse(update.values[4]);
  assert.ok(Math.abs(cutoff - (Date.now() - 10 * 60 * 1000)) < 5000);
  assert.ok(db.calls.some((call) => call.sql.includes("UPDATE devices SET last_seen_at")));
});

test("task lease renewal cannot revive an expired claim with an unchanged token", async () => {
  const db = mockDb();
  const prepare = db.prepare.bind(db);
  db.prepare = (sql) => {
    const statement = prepare(sql);
    if (!sql.includes("UPDATE device_tasks SET claimed_at = ?")) return statement;
    return {
      bind(...values) {
        return {
          first: async () => { db.calls.push({ sql, values }); return null; },
          run: async () => { db.calls.push({ sql, values }); return { success: true }; },
        };
      },
    };
  };
  const response = await worker.fetch(req("/v1/device/tasks/renew", {
    device_id: "redmi-termux", task_id: "task-expired",
    claim_token: "still-current-token-123456789012345",
  }), env({ DEVICE_DB: db }));
  assert.equal(response.status, 409);
  const update = db.calls.find((call) => call.sql.includes("UPDATE device_tasks SET claimed_at = ?"));
  assert.match(update.sql, /claimed_at > \?/);
  assert.equal(update.values[1], "task-expired");
  assert.equal(update.values[3], "still-current-token-123456789012345");
  assert.ok(Date.parse(update.values[4]) < Date.now());
});

test("task lease renewal rejects a claim that has already been reclaimed", async () => {
  const db = mockDb();
  const prepare = db.prepare.bind(db);
  db.prepare = (sql) => {
    const statement = prepare(sql);
    if (!sql.includes("UPDATE device_tasks SET claimed_at = ?")) return statement;
    return {
      bind(...values) {
        return {
          first: async () => { db.calls.push({ sql, values }); return null; },
          run: async () => { db.calls.push({ sql, values }); return { success: true }; },
        };
      },
    };
  };
  const response = await worker.fetch(req("/v1/device/tasks/renew", {
    device_id: "redmi-termux", task_id: "task-1",
    claim_token: "old-claim-token-123456789012345678",
  }), env({ DEVICE_DB: db }));
  assert.equal(response.status, 409);
  assert.ok(db.calls.some((call) => call.sql.includes("UPDATE device_tasks SET claimed_at = ?")));
});

test("task result endpoint completes only the current claim for the authenticated device", async () => {
  const db = mockDb();
  const claimToken = "claim-token-123456789012345678901234";
  const unauthorized = await worker.fetch(new Request(
    "https://jarvis.example/v1/device/tasks/result",
    { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ device_id: "redmi-termux", task_id: "task-1", claim_token: claimToken, status: "completed" }) },
  ), env({ DEVICE_DB: db }));
  assert.equal(unauthorized.status, 401);
  assert.equal(db.calls.some((call) => call.sql.includes("UPDATE device_tasks")), false);

  const invalid = await worker.fetch(req("/v1/device/tasks/result", {
    device_id: "redmi-termux", task_id: "task-1", claim_token: claimToken, status: "running",
  }), env({ DEVICE_DB: db }));
  assert.equal(invalid.status, 400);

  const completed = await worker.fetch(req("/v1/device/tasks/result", {
    device_id: "redmi-termux", task_id: "task-1", claim_token: claimToken, status: "completed",
    result: { ok: true, summary: "Worker tests passed" },
  }), env({ DEVICE_DB: db }));
  const data = await completed.json();
  assert.equal(completed.status, 200);
  assert.equal(data.ok, true);
  assert.equal(data.status, "completed");
  const update = db.calls.find((call) => call.sql.includes("UPDATE device_tasks SET status = ?"));
  assert.ok(update.sql.includes("status = 'claimed' AND claim_token = ? AND claimed_at > ? RETURNING"));
  assert.equal(update.values[5], claimToken);
  assert.ok(Number.isFinite(Date.parse(update.values[6])));
  assert.ok(Date.parse(update.values[6]) < Date.now());
});

test("task result endpoint rejects an expired claim before another worker reclaims it", async () => {
  const db = mockDb();
  const prepare = db.prepare.bind(db);
  db.prepare = (sql) => {
    const statement = prepare(sql);
    if (!sql.includes("UPDATE device_tasks SET status = ?")) return statement;
    return {
      bind(...values) {
        return {
          first: async () => { db.calls.push({ sql, values }); return null; },
          run: async () => { db.calls.push({ sql, values }); return { success: true }; },
        };
      },
    };
  };
  const claimToken = "expired-claim-token-123456789012345678";
  const response = await worker.fetch(req("/v1/device/tasks/result", {
    device_id: "redmi-termux", task_id: "task-expired",
    claim_token: claimToken, status: "completed",
  }), env({ DEVICE_DB: db }));
  assert.equal(response.status, 409);
  const update = db.calls.find((call) => call.sql.includes("UPDATE device_tasks SET status = ?"));
  assert.ok(update.sql.includes("claim_token = ? AND claimed_at > ? RETURNING"));
  assert.equal(update.values[5], claimToken);
  assert.ok(Date.parse(update.values[6]) < Date.now());
  assert.equal(db.calls.some((call) => call.sql.includes("INSERT INTO task_events")), false);
});

test("task result endpoint rejects a result carrying a replaced claim token", async () => {
  const db = mockDb();
  const prepare = db.prepare.bind(db);
  db.prepare = (sql) => {
    const statement = prepare(sql);
    if (!sql.includes("UPDATE device_tasks SET status = ?")) return statement;
    return {
      bind(...values) {
        return {
          first: async () => { db.calls.push({ sql, values }); return null; },
          run: async () => { db.calls.push({ sql, values }); return { success: true }; },
        };
      },
    };
  };
  const oldClaimToken = "old-claim-token-12345678901234567890";
  const response = await worker.fetch(req("/v1/device/tasks/result", {
    device_id: "redmi-termux", task_id: "task-reclaimed",
    claim_token: oldClaimToken, status: "completed",
  }), env({ DEVICE_DB: db }));
  assert.equal(response.status, 409);
  const update = db.calls.find((call) => call.sql.includes("UPDATE device_tasks SET status = ?"));
  assert.equal(update.values[5], oldClaimToken);
  assert.ok(update.sql.includes("claim_token = ? AND claimed_at > ? RETURNING"));
  assert.equal(db.calls.some((call) => call.sql.includes("INSERT INTO task_events")), false);
});
