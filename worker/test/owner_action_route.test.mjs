import test from "node:test";
import assert from "node:assert/strict";
import worker, { handleOwnerActionExecution } from "../src/index.ts";
import { ToolRegistry } from "../src/tool_registry.ts";
import { BrainToolRouter } from "../src/tool_router.ts";
import { D1OwnerApprovalConsumptionStore } from "../src/owner_approval_store.ts";
import { registerPeoplePerHourTools as registerPeoplePerHourToolsRaw } from "../src/peopleperhour_tools.ts";
import { createPairedGatewayHarness } from "./paired_gateway_harness.mjs";

const canonical = value => {
  if (value === null || typeof value !== "object") return JSON.stringify(value);
  if (Array.isArray(value)) return "[" + value.map(canonical).join(",") + "]";
  return "{" + Object.keys(value).sort().map(key => JSON.stringify(key) + ":" + canonical(value[key])).join(",") + "}";
};
const rawToDer = raw => {
  const integer = bytes => {
    let start = 0;
    while (start < bytes.length - 1 && bytes[start] === 0) start++;
    let value = Buffer.from(bytes.subarray(start));
    if (value[0] & 0x80) value = Buffer.concat([Buffer.from([0]), value]);
    return Buffer.concat([Buffer.from([0x02, value.length]), value]);
  };
  const body = Buffer.concat([integer(raw.subarray(0, 32)), integer(raw.subarray(32, 64))]);
  return Buffer.concat([Buffer.from([0x30, body.length]), body]);
};
const responseJson = async response => ({ status: response.status, body: await response.json() });

const qualifiedTestReadiness = async () => ({
  incomeWorkflowReady: true,
  endToEndOperatorReady: true,
  qualificationAttestation: { status: "verified" },
});
const registerPeoplePerHourTools = (registry, env, fetcher) =>
  registerPeoplePerHourToolsRaw(registry, env, fetcher, undefined, qualifiedTestReadiness);

async function fixture() {
  const paired = await createPairedGatewayHarness(worker);
  const ownerKeys = await crypto.subtle.generateKey(
    { name: "ECDSA", namedCurve: "P-256" }, true, ["sign", "verify"],
  );
  const publicJwk = await crypto.subtle.exportKey("jwk", ownerKeys.publicKey);
  const env = paired.env({
    JARVIS_OWNER_APPROVAL_PUBLIC_KEY_JWK: JSON.stringify({
      kty: "EC", crv: "P-256", x: publicJwk.x, y: publicJwk.y,
      use: "sig", alg: "ES256", kid: "owner-key-ci",
    }),
    JARVIS_OWNER_APPROVAL_OWNER_ID: "jarvis-owner-ci",
    JARVIS_OWNER_APPROVAL_SIGNING_KEY_ID: "owner-key-ci",
  });
  const now = Date.now();
  const envelope = {
    schema_version: 1,
    owner_id: "jarvis-owner-ci",
    device_id: "android-ci-device",
    signing_key_id: "owner-key-ci",
    approval_id: "owner-approval-route-ci-123",
    tool_name: "math.calculate",
    input: { expression: "2+2" },
    issued_at_ms: now,
    expires_at_ms: now + 60_000,
  };
  const sign = async value => {
    const unsigned = { ...value };
    delete unsigned.signature;
    const raw = new Uint8Array(await crypto.subtle.sign(
      { name: "ECDSA", hash: "SHA-256" },
      ownerKeys.privateKey,
      new TextEncoder().encode(canonical(unsigned)),
    ));
    return { ...unsigned, signature: Buffer.from(rawToDer(raw)).toString("base64url") };
  };
  const send = async (value, bindings = env) => paired.fetch(
    new Request("https://jarvis.example/v1/owner/actions/execute", {
      method: "POST",
      headers: { "Content-Type": "application/json", "CF-Connecting-IP": "203.0.113.20" },
      body: JSON.stringify(value),
    }),
    bindings,
  );
  return { paired, ownerKeys, env, envelope, sign, send };
}

test("paired-device authentication rejects oversized signed bodies before route dispatch", async () => {
  const { paired, env } = await fixture();
  const request = new Request("https://jarvis.example/v1/owner/actions/execute", {
    method: "POST",
    headers: { "Content-Type": "application/json", "CF-Connecting-IP": "203.0.113.20" },
    body: JSON.stringify({ padding: "x".repeat(25_000) }),
  });
  const response = await paired.fetch(request, env);
  assert.equal(response.status, 413);
  const body = await response.json();
  assert.match(body.error, /Request too large/i);
});

test("paired-device authentication rejects malformed Content-Length before dispatch", async () => {
  const { paired, env } = await fixture();
  const request = new Request("https://jarvis.example/v1/owner/actions/execute", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "Content-Length": "2.0",
      "CF-Connecting-IP": "203.0.113.20",
    },
    body: "{}",
  });
  const response = await paired.fetch(request, env);
  assert.equal(response.status, 400);
  const body = await response.json();
  assert.match(body.error, /invalid|unreadable/i);
});

test("owner action route requires paired-device authentication before owner signature handling", async () => {
  const { env } = await fixture();
  const response = await worker.fetch(new Request("https://jarvis.example/v1/owner/actions/execute", {
    method: "POST", headers: { "Content-Type": "application/json" }, body: "{}",
  }), env);
  assert.equal(response.status, 401);
});

test("owner action route fails closed when the pinned owner key configuration is missing", async () => {
  const { envelope, sign, send, env } = await fixture();
  const signed = await sign(envelope);
  delete env.JARVIS_OWNER_APPROVAL_PUBLIC_KEY_JWK;
  const result = await responseJson(await send(signed, env));
  assert.equal(result.status, 503);
});

test("owner action route rejects a tampered signature before tool routing", async () => {
  const { envelope, sign, send } = await fixture();
  const signed = await sign(envelope);
  signed.input.expression = "99+1";
  const result = await responseJson(await send(signed));
  assert.equal(result.status, 401);
  assert.match(result.body.error, /signature verification failed/i);
});

test("owner action route rejects owner-signed tools that are not registered as consequential gated tools", async () => {
  const { envelope, sign, send } = await fixture();
  const signed = await sign(envelope);
  const result = await responseJson(await send(signed));
  assert.equal(result.status, 403);
  assert.match(result.body.error, /not registered as an owner-approval-gated/i);
});

test("owner action route rejects unknown tool names even when the envelope is correctly signed", async () => {
  const { envelope, sign, send } = await fixture();
  const signed = await sign({ ...envelope, tool_name: "marketplace.unknown.submit" });
  const result = await responseJson(await send(signed));
  assert.equal(result.status, 403);
});

test("owner action route rejects a signed approval presented by another paired Android device", async () => {
  const { env, envelope, sign } = await fixture();
  const signed = await sign({
    ...envelope,
    tool_name: "marketplace.test.proposals.submit",
    input: { proposal: "owner-reviewed" },
  });
  let routerConstructed = false;
  const response = await responseJson(await handleOwnerActionExecution(
    new Request("https://jarvis.example/v1/owner/actions/execute", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(signed),
    }),
    env,
    "different-android-device",
    "https://jarvis.example",
    () => {
      routerConstructed = true;
      throw new Error("Router must not be constructed for a device-mismatched approval.");
    },
  ));
  assert.equal(response.status, 401);
  assert.match(response.body.error, /different paired device/i);
  assert.equal(routerConstructed, false);
});

test("owner action route rejects an envelope signed for a different pinned owner", async () => {
  const { envelope, sign, send, env } = await fixture();
  const signed = await sign(envelope);
  env.JARVIS_OWNER_APPROVAL_OWNER_ID = "other-owner";
  const result = await responseJson(await send(signed, env));
  assert.equal(result.status, 401);
});

test("owner action route rejects oversized request bodies after authenticating the paired device", async () => {
  const { send } = await fixture();
  const result = await responseJson(await send({
    schema_version: 1, owner_id: "jarvis-owner-ci", signing_key_id: "owner-key-ci",
    approval_id: "owner-approval-oversized-123", tool_name: "math.calculate",
    input: { value: "x".repeat(25_000) }, issued_at_ms: Date.now(),
    expires_at_ms: Date.now() + 60_000, signature: "A".repeat(64),
  }));
  assert.equal(result.status, 413);
});

test("owner action route executes one exact signed action and blocks replay with durable D1 consumption", async () => {
  const { env, envelope, sign } = await fixture();
  const toolName = "marketplace.test.proposals.submit";
  const exactInput = { proposal: "owner-reviewed proposal", price_minor: 2500 };
  const signed = await sign({ ...envelope, tool_name: toolName, input: exactInput });
  let sideEffectCount = 0;

  const routerFactory = (bindings) => {
    const registry = new ToolRegistry(
      undefined,
      new D1OwnerApprovalConsumptionStore(bindings.DEVICE_DB),
    );
    registry.register({
      name: toolName,
      version: "test-1",
      description: "Test-only fake marketplace submission; never registered in production.",
      requiredScopes: ["owner:approval"],
      timeoutMs: 1000,
      idempotent: false,
      validate: value => value !== null && typeof value === "object" && !Array.isArray(value),
      execute: async input => {
        sideEffectCount += 1;
        return { submitted: true, proposal: input.proposal, price_minor: input.price_minor };
      },
      verify: (input, output) =>
        output.submitted === true &&
        output.proposal === input.proposal &&
        output.price_minor === input.price_minor,
    });
    return { registry, router: new BrainToolRouter(registry, [toolName]) };
  };

  const sendToAuthenticatedHandler = () => handleOwnerActionExecution(
    new Request("https://jarvis.example/v1/owner/actions/execute", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(signed),
    }),
    env,
    "android-ci-device",
    "https://jarvis.example",
    routerFactory,
  );

  const first = await responseJson(await sendToAuthenticatedHandler());
  assert.equal(first.status, 200);
  assert.equal(first.body.ok, true);
  assert.equal(first.body.approvalId, signed.approval_id);
  assert.equal(first.body.tool, toolName);
  assert.equal(first.body.result.ok, true);
  assert.deepEqual(first.body.result.data, {
    submitted: true,
    proposal: exactInput.proposal,
    price_minor: exactInput.price_minor,
  });
  assert.equal(sideEffectCount, 1);

  const replay = await responseJson(await sendToAuthenticatedHandler());
  assert.equal(replay.status, 403);
  assert.match(replay.body.error, /already consumed/i);
  assert.equal(sideEffectCount, 1);
});

test("owner action route executes a real PeoplePerHour adapter through biometric approval and durable replay protection", async () => {
  const { env, envelope, sign } = await fixture();
  env.PPH_API_KEY = "pph-route-test-key";
  const toolName = "marketplace.peopleperhour.proposals.submit";
  const description = "I will review the food label against the agreed checklist and provide a cited issue log.";
  const exactInput = {
    project_id: 201,
    description,
    amount: 120,
    deposit: 30,
    currency: "USD",
    unit: "fixed",
    items: [{ description: "Food label compliance review", cost: 120 }],
    idempotency_key: "jarvis-pph-route-0001",
  };
  const signed = await sign({ ...envelope, tool_name: toolName, input: exactInput });
  const proposal = {
    id: 401,
    project_id: 201,
    description,
    amount: 120,
    deposit: 30,
    currency: "USD",
    unit: "fixed",
    status: "pending",
    items: exactInput.items,
  };
  let submissionCount = 0;
  const fetcher = async (url, options) => {
    const parsed = new URL(url);
    if (options.method === "GET" && parsed.pathname === "/v3/projects/201") {
      return new Response(JSON.stringify({ data: {
        id: 201, status: "open", open_for_proposals: true,
        pricing: "fixed_price", budget: 150, currency: "USD",
        prefunding_required: false, prefunded: false,
      } }), { status: 200, headers: { "Content-Type": "application/json" } });
    }
    if (options.method === "GET" && parsed.pathname === "/v3/me/proposals") {
      return new Response(JSON.stringify({ data: [] }), { status: 200 });
    }
    if (options.method === "GET" && parsed.pathname === "/v3/me/credits") {
      return new Response(JSON.stringify({ data: { proposal_credits: 5 } }), { status: 200 });
    }
    if (options.method === "POST" && parsed.pathname === "/v3/projects/201/proposals") {
      submissionCount += 1;
      assert.deepEqual(JSON.parse(options.body), {
        description,
        amount: 120,
        deposit: 30,
        unit: "fixed",
        items: exactInput.items,
      });
      assert.equal(options.headers.get("Idempotency-Key"), exactInput.idempotency_key);
      return new Response(JSON.stringify({ data: proposal }), { status: 201 });
    }
    if (options.method === "GET" && parsed.pathname === "/v3/proposals/401") {
      return new Response(JSON.stringify({ data: proposal }), { status: 200 });
    }
    throw new Error("Unexpected PPH route request: " + options.method + " " + parsed.pathname);
  };
  const routerFactory = bindings => {
    const registry = new ToolRegistry(
      undefined,
      new D1OwnerApprovalConsumptionStore(bindings.DEVICE_DB),
    );
    registerPeoplePerHourTools(registry, bindings, fetcher);
    return { registry, router: new BrainToolRouter(registry, [toolName]) };
  };
  const send = () => handleOwnerActionExecution(
    new Request("https://jarvis.example/v1/owner/actions/execute", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(signed),
    }),
    env,
    "android-ci-device",
    "https://jarvis.example",
    routerFactory,
  );

  const first = await responseJson(await send());
  assert.equal(first.status, 200);
  assert.equal(first.body.ok, true);
  assert.equal(first.body.approvalId, signed.approval_id);
  assert.equal(first.body.tool, toolName);
  assert.equal(first.body.result.ok, true);
  assert.equal(first.body.result.data.submitted, true);
  assert.equal(first.body.result.data.proposalId, 401);
  assert.equal(submissionCount, 1);

  const replay = await responseJson(await send());
  assert.equal(replay.status, 403);
  assert.match(replay.body.error, /already consumed/i);
  assert.equal(submissionCount, 1);
});

test("owner action route never manufactures additional tool scopes", async () => {
  const { env, envelope, sign } = await fixture();
  const toolName = "marketplace.test.proposals.submit";
  const signed = await sign({ ...envelope, tool_name: toolName, input: { proposal: "reviewed" } });
  let sideEffectCount = 0;
  const routerFactory = (bindings) => {
    const registry = new ToolRegistry(
      undefined,
      new D1OwnerApprovalConsumptionStore(bindings.DEVICE_DB),
    );
    registry.register({
      name: toolName,
      version: "test-1",
      description: "Test-only tool requiring an independent marketplace scope.",
      requiredScopes: ["owner:approval", "marketplace:write"],
      timeoutMs: 1000,
      idempotent: false,
      validate: value => value !== null && typeof value === "object" && !Array.isArray(value),
      execute: async () => { sideEffectCount += 1; return { submitted: true }; },
    });
    return { registry, router: new BrainToolRouter(registry, [toolName]) };
  };

  const response = await responseJson(await handleOwnerActionExecution(
    new Request("https://jarvis.example/v1/owner/actions/execute", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(signed),
    }),
    env,
    "android-ci-device",
    "https://jarvis.example",
    routerFactory,
  ));
  assert.equal(response.status, 403);
  assert.match(response.body.error, /required permission is not granted/i);
  assert.equal(sideEffectCount, 0);
});

test("owner action route fails closed when durable D1 approval storage is unavailable", async () => {
  const { env, envelope, sign } = await fixture();
  const toolName = "marketplace.test.proposals.submit";
  const signed = await sign({ ...envelope, tool_name: toolName, input: { proposal: "reviewed" } });
  let sideEffectCount = 0;
  const routerFactory = () => {
    const registry = new ToolRegistry();
    registry.register({
      name: toolName,
      version: "test-1",
      description: "Test-only tool requiring durable owner approval consumption.",
      requiredScopes: ["owner:approval"],
      timeoutMs: 1000,
      idempotent: false,
      validate: value => value !== null && typeof value === "object" && !Array.isArray(value),
      execute: async () => { sideEffectCount += 1; return { submitted: true }; },
    });
    return { registry, router: new BrainToolRouter(registry, [toolName]) };
  };
  const response = await responseJson(await handleOwnerActionExecution(
    new Request("https://jarvis.example/v1/owner/actions/execute", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(signed),
    }),
    env, "android-ci-device", "https://jarvis.example", routerFactory,
  ));
  assert.equal(response.status, 503);
  assert.match(response.body.error, /durable one-time owner approval storage is unavailable/i);
  assert.equal(sideEffectCount, 0);
});

test("owner action route does not report success when the provider postcondition fails", async () => {
  const { env, envelope, sign } = await fixture();
  const toolName = "marketplace.test.proposals.submit";
  const signed = await sign({ ...envelope, tool_name: toolName, input: { proposal: "reviewed" } });
  let sideEffectCount = 0;
  const routerFactory = bindings => {
    const registry = new ToolRegistry(
      undefined,
      new D1OwnerApprovalConsumptionStore(bindings.DEVICE_DB),
    );
    registry.register({
      name: toolName,
      version: "test-1",
      description: "Test-only provider whose claimed receipt does not match the requested action.",
      requiredScopes: ["owner:approval"],
      timeoutMs: 1000,
      idempotent: false,
      validate: value => value !== null && typeof value === "object" && !Array.isArray(value),
      execute: async () => { sideEffectCount += 1; return { submitted: true, proposal: "different payload" }; },
      verify: (input, output) => output.submitted === true && output.proposal === input.proposal,
    });
    return { registry, router: new BrainToolRouter(registry, [toolName]) };
  };
  const response = await responseJson(await handleOwnerActionExecution(
    new Request("https://jarvis.example/v1/owner/actions/execute", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(signed),
    }),
    env, "android-ci-device", "https://jarvis.example", routerFactory,
  ));
  assert.equal(response.status, 409);
  assert.match(response.body.error, /output failed verification/i);
  assert.equal(response.body.ok, false);
  assert.equal(sideEffectCount, 1);
});
