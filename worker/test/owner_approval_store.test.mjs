import test from "node:test";
import assert from "node:assert/strict";
import { D1OwnerApprovalConsumptionStore } from "../src/owner_approval_store.ts";

test("D1 owner approval store atomically accepts an approval ID only once", async () => {
  const consumed = new Set();
  let capturedSql = "";
  let capturedValues = [];
  const db = {
    prepare(sql) {
      capturedSql = sql;
      return {
        bind(...values) {
          capturedValues = values;
          return {
            async run() {
              const id = values[0];
              if (consumed.has(id)) return { meta: { changes: 0 } };
              consumed.add(id);
              return { meta: { changes: 1 } };
            },
          };
        },
      };
    },
  };
  const store = new D1OwnerApprovalConsumptionStore(db);
  const approval = {
    approvalId: "approval-d1-once-123",
    toolName: "marketplace.upwork.proposal.submit",
    inputCanonical: '{"proposal":"exact-reviewed-text"}',
    expiresAt: Date.now() + 60_000,
  };

  const concurrentResults = await Promise.all(Array.from({ length: 12 }, () => store.consume(approval)));
  assert.equal(concurrentResults.filter(Boolean).length, 1);
  assert.equal(concurrentResults.filter((value) => !value).length, 11);
  assert.match(capturedSql, /^INSERT OR IGNORE INTO owner_action_approvals/);
  assert.equal(capturedValues[0], approval.approvalId);
  assert.equal(capturedValues[1], approval.toolName);
  assert.match(capturedValues[2], /^[0-9a-f]{64}$/);
  assert.equal(capturedValues[3], approval.expiresAt);
});

test("D1 owner approval store rejects expired and malformed IDs without touching storage", async () => {
  let writes = 0;
  const store = new D1OwnerApprovalConsumptionStore({
    prepare() {
      return { bind() { return { async run() { writes += 1; return { meta: { changes: 1 } }; } }; } };
    },
  });
  assert.equal(await store.consume({
    approvalId: "approval-expired-123",
    toolName: "marketplace.upwork.proposal.submit",
    inputCanonical: "{}",
    expiresAt: Date.now() - 1,
  }), false);
  assert.equal(await store.consume({
    approvalId: "bad id",
    toolName: "marketplace.upwork.proposal.submit",
    inputCanonical: "{}",
    expiresAt: Date.now() + 60_000,
  }), false);
  assert.equal(writes, 0);
});

test("D1 owner approval store propagates database failures so callers can fail closed", async () => {
  const store = new D1OwnerApprovalConsumptionStore({
    prepare() {
      return { bind() { return { async run() { throw new Error("D1 unavailable"); } }; } };
    },
  });
  await assert.rejects(
    store.consume({
      approvalId: "approval-d1-failure-123",
      toolName: "marketplace.upwork.proposal.submit",
      inputCanonical: '{"proposal":"reviewed"}',
      expiresAt: Date.now() + 60_000,
    }),
    /D1 unavailable/,
  );
});
