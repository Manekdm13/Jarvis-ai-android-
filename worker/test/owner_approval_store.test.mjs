import test from "node:test";
import assert from "node:assert/strict";
import { D1OwnerApprovalConsumptionStore } from "../src/owner_approval_store.ts";

test("D1 owner approval store atomically accepts an approval ID only once", async () => {
  const consumed = new Set();
  const statements = [];
  const db = {
    prepare(sql) {
      return {
        bind(...values) {
          return {
            async run() {
              statements.push({ sql, values });
              if (sql.startsWith("DELETE FROM owner_action_approvals")) {
                return { meta: { changes: 0 } };
              }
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
  assert.equal(statements.filter(item => item.sql.startsWith("DELETE FROM owner_action_approvals")).length, 12);
  const inserts = statements.filter(item => item.sql.startsWith("INSERT OR IGNORE INTO owner_action_approvals"));
  assert.equal(inserts.length, 12);
  assert.equal(inserts[0].values[0], approval.approvalId);
  assert.equal(inserts[0].values[1], approval.toolName);
  assert.match(inserts[0].values[2], /^[0-9a-f]{64}$/);
  assert.equal(inserts[0].values[3], approval.expiresAt);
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

test("D1 owner approval store prunes only expired approval rows before recording a new one", async () => {
  const statements = [];
  const store = new D1OwnerApprovalConsumptionStore({
    prepare(sql) {
      return {
        bind(...values) {
          return {
            async run() {
              statements.push({ sql, values });
              return { meta: { changes: sql.startsWith("INSERT") ? 1 : 3 } };
            },
          };
        },
      };
    },
  });
  const nowBefore = Date.now();
  assert.equal(await store.consume({
    approvalId: "approval-prune-check-123",
    toolName: "marketplace.peopleperhour.proposals.submit",
    inputCanonical: "{}",
    expiresAt: nowBefore + 60_000,
  }), true);
  assert.equal(statements.length, 2);
  assert.match(statements[0].sql, /^DELETE FROM owner_action_approvals WHERE expires_at_ms <= \?$/);
  assert.ok(Number.isSafeInteger(statements[0].values[0]));
  assert.ok(statements[0].values[0] >= nowBefore);
  assert.match(statements[1].sql, /^INSERT OR IGNORE INTO owner_action_approvals/);
});
