import test from "node:test";
import assert from "node:assert/strict";
import { ToolRegistry, MemoryIdempotencyStore, MemoryOwnerApprovalConsumptionStore, ToolExecutionError } from "../src/tool_registry.ts";

const numberInput = (value) => value && typeof value === "object" &&
  !Array.isArray(value) && typeof value.value === "number" && Number.isFinite(value.value);

const definition = (overrides = {}) => ({
  name: "math.double",
  version: "1.0.0",
  description: "Double a finite number.",
  requiredScopes: ["math:calculate"],
  timeoutMs: 500,
  idempotent: true,
  maxAttempts: 2,
  retryDelayMs: 0,
  validate: numberInput,
  execute: async ({ value }) => ({ result: value * 2 }),
  ...overrides,
});

test("registry lists only server-registered tool metadata", () => {
  const registry = new ToolRegistry();
  registry.register(definition());
  assert.deepEqual(registry.list(), [{
    name: "math.double",
    version: "1.0.0",
    description: "Double a finite number.",
    requiredScopes: ["math:calculate"],
    idempotent: true,
    hasPostconditionVerifier: false,
  }]);
});

test("registry exposes whether a server-owned postcondition verifier is registered", () => {
  const registry = new ToolRegistry();
  registry.register(definition({ verify: (_input, output) => output.result === 42 }));
  assert.equal(registry.list()[0].hasPostconditionVerifier, true);
});

test("schema validation happens before execution", async () => {
  let calls = 0;
  const registry = new ToolRegistry();
  registry.register(definition({ execute: async () => { calls += 1; return { result: 2 }; } }));
  const result = await registry.execute("math.double", { value: "2" }, {
    grantedScopes: ["math:calculate"],
  });
  assert.equal(result.ok, false);
  assert.match(result.error, /schema validation/);
  assert.equal(calls, 0);
});

test("authorization is checked before a tool handler can run", async () => {
  let calls = 0;
  const registry = new ToolRegistry();
  registry.register(definition({ execute: async () => { calls += 1; return { result: 2 }; } }));
  const result = await registry.execute("math.double", { value: 1 });
  assert.equal(result.ok, false);
  assert.match(result.error, /authorization denied/);
  assert.equal(calls, 0);
});

test("successful execution includes verifiable provenance metadata", async () => {
  const registry = new ToolRegistry();
  registry.register(definition());
  const result = await registry.execute("math.double", { value: 21 }, {
    grantedScopes: ["math:calculate"], requestId: "req-42",
  });
  assert.equal(result.ok, true);
  assert.deepEqual(result.data, { result: 42 });
  assert.equal(result.provenance.tool, "math.double");
  assert.equal(result.provenance.version, "1.0.0");
  assert.equal(result.provenance.requestId, "req-42");
  assert.equal(result.provenance.attempts, 1);
  assert.equal(result.provenance.source, "jarvis-tool-registry");
  assert.ok(Date.parse(result.provenance.completedAt) >= Date.parse(result.provenance.startedAt));
});

test("idempotent calls reuse the stored result and reject key reuse with changed input", async () => {
  let calls = 0;
  const registry = new ToolRegistry(new MemoryIdempotencyStore());
  registry.register(definition({ execute: async ({ value }) => {
    calls += 1;
    return { result: value * 2 };
  } }));
  const options = { grantedScopes: ["math:calculate"], idempotencyKey: "same-request" };
  const first = await registry.execute("math.double", { value: 5 }, options);
  const second = await registry.execute("math.double", { value: 5 }, options);
  const conflict = await registry.execute("math.double", { value: 6 }, options);
  assert.equal(first.ok, true);
  assert.equal(first.provenance.idempotency, "stored");
  assert.equal(second.ok, true);
  assert.equal(second.provenance.idempotency, "hit");
  assert.deepEqual(second.data, { result: 10 });
  assert.equal(conflict.ok, false);
  assert.match(conflict.error, /different input/);
  assert.equal(calls, 1);
});

test("only explicitly retryable failures are retried, within the configured bound", async () => {
  let calls = 0;
  const registry = new ToolRegistry();
  registry.register(definition({
    execute: async () => {
      calls += 1;
      if (calls === 1) throw new ToolExecutionError("temporary upstream failure", true);
      return { result: 8 };
    },
  }));
  const result = await registry.execute("math.double", { value: 4 }, {
    grantedScopes: ["math:calculate"],
  });
  assert.equal(result.ok, true);
  assert.equal(calls, 2);
  assert.equal(result.provenance.attempts, 2);
});

test("non-idempotent tools never retry even when a larger retry budget is configured", async () => {
  let calls = 0;
  const registry = new ToolRegistry();
  registry.register(definition({
    idempotent: false,
    execute: async () => {
      calls += 1;
      throw new ToolExecutionError("temporary failure", true);
    },
  }));
  const result = await registry.execute("math.double", { value: 4 }, {
    grantedScopes: ["math:calculate"],
  });
  assert.equal(result.ok, false);
  assert.equal(calls, 1);
  assert.equal(result.provenance.attempts, 1);
});

test("timeout aborts the handler and returns a bounded failure", async () => {
  const registry = new ToolRegistry();
  registry.register(definition({
    timeoutMs: 50,
    execute: async (_input, context) => new Promise((resolve, reject) => {
      context.signal.addEventListener("abort", () => reject(new Error("aborted")), { once: true });
    }),
  }));
  const result = await registry.execute("math.double", { value: 1 }, {
    grantedScopes: ["math:calculate"],
  });
  assert.equal(result.ok, false);
  assert.match(result.error, /timed out/i);
  assert.equal(result.provenance.attempts, 2);
});

test("registry rejects duplicate and unsafe tool definitions", () => {
  const registry = new ToolRegistry();
  registry.register(definition());
  assert.throws(() => registry.register(definition()), /already registered/);
  assert.throws(() => new ToolRegistry().register(definition({ name: "math;delete" })), /dotted identifier/);
  assert.throws(() => new ToolRegistry().register(definition({ timeoutMs: 1 })), /timeout/);
});

test("consequential marketplace and payment tools cannot register without owner approval scope", () => {
  const sensitiveNames = [
    "marketplace.upwork.proposals.submit",
    "marketplace.fiverr.inbox.message.send",
    "google.sheets.share",
    "google.sheets.write",
    "payout.destination.update",
    "payment.transfer",
    "device.apps.install",
  ];
  for (const name of sensitiveNames) {
    assert.throws(
      () => new ToolRegistry().register(definition({ name, requiredScopes: ["marketplace:write"] })),
      /owner:approval scope/
    );
  }
});

test("consequential tools with owner approval scope still fail closed for public chat's empty scope set", async () => {
  let calls = 0;
  const registry = new ToolRegistry();
  registry.register(definition({
    name: "marketplace.upwork.proposals.submit",
    requiredScopes: ["owner:approval", "marketplace:write"],
    execute: async () => { calls += 1; return { result: 1 }; },
  }));
  const publicChatAttempt = await registry.execute(
    "marketplace.upwork.proposals.submit", { value: 1 }, { grantedScopes: [] }
  );
  assert.equal(publicChatAttempt.ok, false);
  assert.match(publicChatAttempt.error, /authorization denied/);
  assert.equal(calls, 0);

  const partialAttempt = await registry.execute(
    "marketplace.upwork.proposals.submit", { value: 1 },
    { grantedScopes: ["marketplace:write"] }
  );
  assert.equal(partialAttempt.ok, false);
  assert.equal(calls, 0);
});

test("private research preparation remains available without an owner approval scope", () => {
  const registry = new ToolRegistry();
  registry.register(definition({
    name: "business.research.deliver",
    requiredScopes: [],
  }));
  assert.equal(registry.list()[0].name, "business.research.deliver");
});

test("owner approval must match the exact consequential tool and canonical input", async () => {
  let calls = 0;
  const registry = new ToolRegistry(new MemoryIdempotencyStore(), new MemoryOwnerApprovalConsumptionStore());
  registry.register(definition({
    name: "marketplace.upwork.proposal.submit",
    requiredScopes: ["owner:approval", "marketplace:write"],
    execute: async () => { calls += 1; return { result: 1 }; },
  }));
  const approval = {
    approvalId: "approval-123456",
    toolName: "marketplace.upwork.proposal.submit",
    inputCanonical: '{"value":1}',
    expiresAt: Date.now() + 120_000,
  };
  const missing = await registry.execute(
    approval.toolName, { value: 1 },
    { grantedScopes: ["owner:approval", "marketplace:write"] }
  );
  assert.equal(missing.ok, false);
  assert.match(missing.error, /exact tool and input/);

  const wrongInput = await registry.execute(
    approval.toolName, { value: 2 },
    { grantedScopes: ["owner:approval", "marketplace:write"], ownerApproval: approval }
  );
  assert.equal(wrongInput.ok, false);
  assert.equal(calls, 0);

  const wrongTool = await registry.execute(
    "marketplace.upwork.proposal.submit", { value: 1 },
    { grantedScopes: ["owner:approval", "marketplace:write"], ownerApproval: { ...approval, toolName: "marketplace.upwork.proposal.cancel" } }
  );
  assert.equal(wrongTool.ok, false);
  assert.equal(calls, 0);

  const expired = await registry.execute(
    approval.toolName, { value: 1 },
    { grantedScopes: ["owner:approval", "marketplace:write"], ownerApproval: { ...approval, expiresAt: Date.now() - 1 } }
  );
  assert.equal(expired.ok, false);
  assert.equal(calls, 0);

  const approved = await registry.execute(
    approval.toolName, { value: 1 },
    { grantedScopes: ["owner:approval", "marketplace:write"], ownerApproval: approval }
  );
  assert.equal(approved.ok, true);
  assert.equal(calls, 1);

  const replay = await registry.execute(
    approval.toolName, { value: 1 },
    { grantedScopes: ["owner:approval", "marketplace:write"], ownerApproval: approval }
  );
  assert.equal(replay.ok, false);
  assert.match(replay.error, /already consumed/);
  assert.equal(calls, 1);
});

test("consequential execution fails closed without durable approval consumption storage", async () => {
  let calls = 0;
  const registry = new ToolRegistry();
  registry.register(definition({
    name: "marketplace.upwork.proposal.submit",
    requiredScopes: ["owner:approval", "marketplace:write"],
    execute: async () => { calls += 1; return { result: 1 }; },
  }));
  const approval = {
    approvalId: "approval-no-store-123",
    toolName: "marketplace.upwork.proposal.submit",
    inputCanonical: '{"value":1}',
    expiresAt: Date.now() + 60_000,
  };
  const result = await registry.execute(approval.toolName, { value: 1 }, {
    grantedScopes: ["owner:approval", "marketplace:write"],
    ownerApproval: approval,
  });
  assert.equal(result.ok, false);
  assert.match(result.error, /storage is unavailable/);
  assert.equal(calls, 0);
});

test("failed consequential action consumes its owner approval and requires a fresh one", async () => {
  let calls = 0;
  const registry = new ToolRegistry(new MemoryIdempotencyStore(), new MemoryOwnerApprovalConsumptionStore());
  registry.register(definition({
    name: "marketplace.upwork.proposal.submit",
    requiredScopes: ["owner:approval", "marketplace:write"],
    execute: async () => {
      calls += 1;
      throw new ToolExecutionError("Marketplace temporarily unavailable.");
    },
  }));
  const approval = {
    approvalId: "approval-failed-action-123",
    toolName: "marketplace.upwork.proposal.submit",
    inputCanonical: '{"value":1}',
    expiresAt: Date.now() + 60_000,
  };
  const options = {
    grantedScopes: ["owner:approval", "marketplace:write"],
    ownerApproval: approval,
  };
  const first = await registry.execute(approval.toolName, { value: 1 }, options);
  assert.equal(first.ok, false);
  assert.match(first.error, /temporarily unavailable/);
  const replay = await registry.execute(approval.toolName, { value: 1 }, options);
  assert.equal(replay.ok, false);
  assert.match(replay.error, /already consumed/);
  assert.equal(calls, 1);
});


test("every explicitly owner-approval-scoped tool requires exact approval and durable one-time consumption", async () => {
  let calls = 0;
  const registry = new ToolRegistry(new MemoryIdempotencyStore(), new MemoryOwnerApprovalConsumptionStore());
  registry.register(definition({
    name: "internal.workflow.prepare",
    requiredScopes: ["owner:approval", "internal:prepare"],
    execute: async () => { calls += 1; return { result: 1 }; },
  }));
  const approval = {
    approvalId: "approval-explicit-scope-123",
    toolName: "internal.workflow.prepare",
    inputCanonical: '{"value":1}',
    expiresAt: Date.now() + 60_000,
  };
  const scopes = ["owner:approval", "internal:prepare"];

  const preflightWithoutApproval = registry.preflight(
    approval.toolName, { value: 1 }, { grantedScopes: scopes },
  );
  assert.equal(preflightWithoutApproval.ok, false);
  assert.match(preflightWithoutApproval.error, /exact tool and input/);

  const missing = await registry.execute(approval.toolName, { value: 1 }, { grantedScopes: scopes });
  assert.equal(missing.ok, false);
  assert.match(missing.error, /exact tool and input/);

  const wrongInput = await registry.execute(approval.toolName, { value: 2 }, {
    grantedScopes: scopes, ownerApproval: approval,
  });
  assert.equal(wrongInput.ok, false);
  assert.equal(calls, 0);

  const first = await registry.execute(approval.toolName, { value: 1 }, {
    grantedScopes: scopes, ownerApproval: approval,
  });
  assert.equal(first.ok, true);
  assert.equal(calls, 1);

  const replay = await registry.execute(approval.toolName, { value: 1 }, {
    grantedScopes: scopes, ownerApproval: approval,
  });
  assert.equal(replay.ok, false);
  assert.match(replay.error, /already consumed/);
  assert.equal(calls, 1);
});
