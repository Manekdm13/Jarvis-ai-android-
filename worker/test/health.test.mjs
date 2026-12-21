import test from "node:test";
import assert from "node:assert/strict";
import worker from "../src/index.ts";

const healthRequest = () => new Request("https://jarvis.example/health");

test("public gateway health is unavailable when the required D1 binding is missing", async () => {
  const response = await worker.fetch(healthRequest(), {
    CHAT_LIMITER: { limit: async () => ({ success: true }) },
  });
  const body = await response.json();

  assert.equal(response.status, 503);
  assert.equal(body.ok, false);
  assert.equal(body.checks.device_db, "unavailable");
});

test("public gateway health only reports ready after a successful D1 probe", async () => {
  let probedSql = "";
  const response = await worker.fetch(healthRequest(), {
    DEVICE_DB: {
      prepare(sql) {
        probedSql = sql;
        return { first: async () => ({ ready: 1 }) };
      },
    },
    CHAT_LIMITER: { limit: async () => ({ success: true }) },
  });
  const body = await response.json();

  assert.equal(probedSql, "SELECT 1 AS ready");
  assert.equal(response.status, 200);
  assert.equal(body.ok, true);
  assert.equal(body.checks.device_db, "ok");
});

test("public gateway health fails closed when D1 cannot execute the probe", async () => {
  const response = await worker.fetch(healthRequest(), {
    DEVICE_DB: {
      prepare() {
        return { first: async () => { throw new Error("database unavailable"); } };
      },
    },
    CHAT_LIMITER: { limit: async () => ({ success: true }) },
  });
  const body = await response.json();

  assert.equal(response.status, 503);
  assert.equal(body.ok, false);
  assert.equal(body.checks.device_db, "unavailable");
});
