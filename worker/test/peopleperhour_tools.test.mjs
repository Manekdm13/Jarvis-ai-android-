import test from "node:test";
import assert from "node:assert/strict";
import { ToolRegistry, MemoryOwnerApprovalConsumptionStore } from "../src/tool_registry.ts";
import { PeoplePerHourClient, registerPeoplePerHourTools as registerPeoplePerHourToolsRaw } from "../src/peopleperhour_tools.ts";

const canonical = value => {
  if (value === null || typeof value !== "object") return JSON.stringify(value);
  if (Array.isArray(value)) return "[" + value.map(canonical).join(",") + "]";
  return "{" + Object.keys(value).sort().map(key => JSON.stringify(key) + ":" + canonical(value[key])).join(",") + "}";
};
const json = (data, status = 200) => new Response(JSON.stringify({ data }), {
  status, headers: { "Content-Type": "application/json", "X-Request-Id": "pph-test-request" },
});

const allQualifiedCapabilities = [
  "marketplace_access",
  "owner_authenticated_session",
  "owner_delegation_policy",
  "dedicated_work_executor",
  "artifact_quality_and_delivery",
  "writing_artifact_delivery",
  "earnings_and_payout_tracking",
  "payout_adapter",
  "user_payout_destination",
].map(id => ({ id, status: "qualified" }));
const qualifiedTestReadiness = async () => ({
  capabilities: allQualifiedCapabilities,
  qualificationAttestation: { status: "verified" },
});
const registerPeoplePerHourTools = (registry, env, fetcher = fetch, artifactReader, readiness = qualifiedTestReadiness) =>
  registerPeoplePerHourToolsRaw(registry, env, fetcher, artifactReader, readiness);

function ownerApproval(toolName, input) {
  return {
    approvalId: "owner-approval-pph-test-0001",
    toolName,
    inputCanonical: canonical(input),
    expiresAt: Date.now() + 60_000,
  };
}

test("PeoplePerHour tools remain unavailable without a member key or explicit sandbox switch", () => {
  const registry = new ToolRegistry();
  assert.equal(registerPeoplePerHourTools(registry, {}), false);
  assert.equal(registry.list().length, 0);
});


test("live PeoplePerHour consequential actions fail closed without independent stage qualification", async () => {
  const registry = new ToolRegistry(undefined, new MemoryOwnerApprovalConsumptionStore());
  let providerCalls = 0;
  const fetcher = async () => { providerCalls += 1; return json({}); };
  const unqualifiedReadiness = async () => ({
    capabilities: [
      { id: "marketplace_access", status: "wired_unqualified" },
      { id: "owner_authenticated_session", status: "qualified" },
      { id: "owner_delegation_policy", status: "qualified" },
    ],
    qualificationAttestation: { status: "verified" },
  });
  registerPeoplePerHourToolsRaw(registry, { PPH_API_KEY: "pph-live-key" }, fetcher, undefined, unqualifiedReadiness);
  const input = {
    project_id: 201,
    description: "A sufficiently detailed and specific proposal.",
    amount: 120,
    deposit: 30,
    currency: "USD",
    unit: "fixed",
    items: [{ description: "Review", cost: 120 }],
    idempotency_key: "jarvis-pph-unqualified-001",
  };
  const toolName = "marketplace.peopleperhour.proposals.submit";
  const result = await registry.execute(toolName, input, {
    grantedScopes: ["owner:approval"],
    ownerApproval: ownerApproval(toolName, input),
  });
  assert.equal(result.ok, false);
  assert.match(result.error, /marketplace_access/);
  assert.equal(providerCalls, 0, "an unqualified live action must not contact PeoplePerHour");
});

test("project discovery uses the fixed official HTTPS origin and never exposes the bearer key", async () => {
  const calls = [];
  const fetcher = async (url, options) => {
    calls.push({ url: String(url), options });
    return json({
      items: [{ id: 201, title: "Food product label review", currency: "USD", open_for_proposals: true }],
      pagination: { next: null },
    });
  };
  const registry = new ToolRegistry();
  assert.equal(registerPeoplePerHourTools(registry, { PPH_API_KEY: "pph-secret-test-value" }, fetcher), true);
  const result = await registry.execute(
    "marketplace.peopleperhour.projects.search",
    { q: "food label", limit: 10, open: true, location_type: "remote" },
    { grantedScopes: [], requestId: "pph-search-test" },
  );
  assert.equal(result.ok, true);
  assert.equal(result.data.environment, "live");
  assert.equal(result.data.projects[0].id, 201);
  assert.equal(calls.length, 1);
  assert.equal(new URL(calls[0].url).origin, "https://www.peopleperhour.com");
  assert.equal(new URL(calls[0].url).pathname, "/v3/projects");
  assert.equal(new URL(calls[0].url).searchParams.get("q"), "food label");
  assert.equal(calls[0].options.headers.get("Authorization"), "Bearer pph-secret-test-value");
  assert.equal(JSON.stringify(result).includes("pph-secret-test-value"), false);
});

test("account-recommended projects use the connected seller profile feed", async () => {
  const calls = [];
  const fetcher = async (url, options) => {
    const parsed = new URL(url);
    calls.push({ path: parsed.pathname, query: parsed.searchParams, method: options.method });
    return json({
      items: [{
        id: 202,
        title: "Food label compliance research",
        status: "open",
        open_for_proposals: true,
        prefunded: true,
        currency: "GBP",
        pricing: "fixed_price",
      }],
      links: { next: null },
    });
  };
  const registry = new ToolRegistry();
  registerPeoplePerHourTools(registry, { PPH_API_KEY: "pph-live-key" }, fetcher);
  const result = await registry.execute(
    "marketplace.peopleperhour.projects.recommended",
    {},
    { grantedScopes: [] },
  );
  assert.equal(result.ok, true);
  assert.equal(result.data.projects[0].id, 202);
  assert.equal(calls.length, 1);
  assert.equal(calls[0].path, "/v3/me/recommended-projects");
  assert.equal(calls[0].query.get("page"), "1");
  assert.equal(calls[0].query.get("limit"), "20");
});

test("proposal submission consumes exact owner approval, checks open project and currency, then reads exact postcondition", async () => {
  const calls = [];
  const proposal = {
    id: 401,
    project_id: 201,
    description: "I will check the product label against the agreed regulatory checklist.",
    amount: 120,
    deposit: 30,
    currency: "USD",
    unit: "fixed",
    status: "pending",
    items: [{ description: "Label compliance review", cost: 120 }],
  };
  const fetcher = async (url, options) => {
    const parsed = new URL(url);
    calls.push({ url: parsed, options });
    if (options.method === "GET" && parsed.pathname === "/v3/projects/201") {
      return json({ id: 201, status: "open", open_for_proposals: true, pricing: "fixed_price", budget: 150, currency: "USD" });
    }
    if (options.method === "GET" && parsed.pathname === "/v3/me/proposals") return json([]);

    if (options.method === "GET" && parsed.pathname === "/v3/me/credits") {
      return json({ proposal_credits: 5, featured_proposal_credits: 1 });
    }
    if (options.method === "POST" && parsed.pathname === "/v3/projects/201/proposals") {
      return json(proposal, 201);
    }
    if (options.method === "GET" && parsed.pathname === "/v3/proposals/401") {
      return json(proposal);
    }
    throw new Error("Unexpected provider request " + options.method + " " + parsed.pathname);
  };
  const registry = new ToolRegistry(undefined, new MemoryOwnerApprovalConsumptionStore());
  const proposalStageReadiness = async () => ({
    capabilities: [
      { id: "marketplace_access", status: "qualified" },
      { id: "owner_authenticated_session", status: "qualified" },
      { id: "owner_delegation_policy", status: "qualified" },
      // Deliberately no executor, artifact-delivery, earnings or payout qualifications:
      // those are later lifecycle stages and must not block a proposal.
    ],
    qualificationAttestation: { status: "verified" },
  });
  registerPeoplePerHourTools(registry, { PPH_API_KEY: "pph-live-key" }, fetcher, undefined, proposalStageReadiness);
  const input = {
    project_id: 201,
    description: proposal.description,
    amount: 120,
    deposit: 30,
    currency: "USD",
    unit: "fixed",
    items: [{ description: "Label compliance review", cost: 120 }],
    idempotency_key: "jarvis-pph-operation-0001",
  };
  const toolName = "marketplace.peopleperhour.proposals.submit";
  const result = await registry.execute(toolName, input, {
    grantedScopes: ["owner:approval"],
    ownerApproval: ownerApproval(toolName, input),
    requestId: "owner-approval-pph-test-0001",
  });
  assert.equal(result.ok, true);
  assert.equal(result.data.submitted, true);
  assert.equal(result.data.proposalId, 401);
  assert.equal(result.data.projectId, 201);
  assert.equal(calls.filter(call => call.options.method === "POST").length, 1);
  const post = calls.find(call => call.options.method === "POST");
  assert.equal(post.options.headers.get("Idempotency-Key"), input.idempotency_key);
  assert.deepEqual(JSON.parse(post.options.body), {
    description: proposal.description,
    amount: 120,
    deposit: 30,
    unit: "fixed",
    items: input.items,
  });
  const replay = await registry.execute(toolName, input, {
    grantedScopes: ["owner:approval"],
    ownerApproval: ownerApproval(toolName, input),
    requestId: "owner-approval-pph-test-0001",
  });
  assert.equal(replay.ok, false);
  assert.match(replay.error, /already consumed/i);
  assert.equal(calls.filter(call => call.options.method === "POST").length, 1);
});

test("proposal is not submitted after the project closes or changes currency", async () => {
  let postCount = 0;
  const fetcher = async (url, options) => {
    const parsed = new URL(url);
    if (options.method === "POST") postCount++;
    return json({ id: 201, status: "closed", open_for_proposals: false, pricing: "fixed_price", budget: 150, currency: "USD" });
  };
  const registry = new ToolRegistry(undefined, new MemoryOwnerApprovalConsumptionStore());
  registerPeoplePerHourTools(registry, { PPH_API_KEY: "pph-live-key" }, fetcher);
  const input = {
    project_id: 201, description: "A sufficiently detailed and specific proposal.", amount: 120,
    deposit: 30, currency: "USD", unit: "fixed",
    items: [{ description: "Review", cost: 120 }], idempotency_key: "jarvis-pph-operation-0002",
  };
  const name = "marketplace.peopleperhour.proposals.submit";
  const result = await registry.execute(name, input, {
    grantedScopes: ["owner:approval"], ownerApproval: ownerApproval(name, input),
  });
  assert.equal(result.ok, false);
  assert.match(result.error, /no longer open/i);
  assert.equal(postCount, 0);
});

test("proposal POST is not repeated when provider reconciliation cannot confirm its exact outcome", async () => {
  let postCount = 0;
  const fetcher = async (url, options) => {
    const parsed = new URL(url);
    if (options.method === "GET" && parsed.pathname === "/v3/projects/201") {
      return json({ id: 201, status: "open", open_for_proposals: true, pricing: "fixed_price", budget: 150, currency: "USD" });
    }
    if (options.method === "GET" && parsed.pathname === "/v3/me/proposals") return json([]);

    if (options.method === "GET" && parsed.pathname === "/v3/me/credits") {
      return json({ proposal_credits: 5, featured_proposal_credits: 1 });
    }
    if (options.method === "POST") {
      postCount++;
      return json({ id: 401, project_id: 201 }, 201);
    }
    if (options.method === "GET" && parsed.pathname === "/v3/proposals/401") {
      return json({
        id: 401,
        project_id: 201,
        description: "A sufficiently detailed and specific proposal.",
        amount: 120,
        deposit: 30,
        currency: "USD",
        unit: "fixed",
        items: [{ description: "Review", cost: 119 }],
      });
    }
    throw new Error("Unexpected provider request");
  };
  const registry = new ToolRegistry(undefined, new MemoryOwnerApprovalConsumptionStore());
  registerPeoplePerHourTools(registry, { PPH_API_KEY: "pph-live-key" }, fetcher);
  const input = {
    project_id: 201, description: "A sufficiently detailed and specific proposal.", amount: 120,
    deposit: 30, currency: "USD", unit: "fixed",
    items: [{ description: "Review", cost: 120 }], idempotency_key: "jarvis-pph-operation-0003",
  };
  const name = "marketplace.peopleperhour.proposals.submit";
  const result = await registry.execute(name, input, {
    grantedScopes: ["owner:approval"], ownerApproval: ownerApproval(name, input),
  });
  assert.equal(result.ok, false);
  assert.match(result.error, /postcondition could not be verified/i);
  assert.equal(postCount, 1);
});

test("proposal submission refuses an existing pending or accepted proposal for the same project", async () => {
  let postCount = 0;
  const fetcher = async (url, options) => {
    const parsed = new URL(url);
    if (options.method === "GET" && parsed.pathname === "/v3/projects/201") {
      return json({ id: 201, status: "open", open_for_proposals: true, pricing: "fixed_price", budget: 150, currency: "USD" });
    }
    if (options.method === "GET" && parsed.pathname === "/v3/me/proposals") {
      return json([{ id: 402, project_id: 201, status: "pending" }]);
    }
    if (options.method === "POST") postCount++;
    return json({});
  };
  const registry = new ToolRegistry(undefined, new MemoryOwnerApprovalConsumptionStore());
  registerPeoplePerHourTools(registry, { PPH_API_KEY: "pph-live-key" }, fetcher);
  const input = {
    project_id: 201,
    description: "A specific, truthful proposal for the reviewed project.",
    amount: 120,
    deposit: 30,
    currency: "USD",
    unit: "fixed",
    items: [{ description: "Food label review", cost: 120 }],
    idempotency_key: "jarvis-pph-operation-0008",
  };
  const name = "marketplace.peopleperhour.proposals.submit";
  const result = await registry.execute(name, input, {
    grantedScopes: ["owner:approval"],
    ownerApproval: ownerApproval(name, input),
  });
  assert.equal(result.ok, false);
  assert.match(result.error, /already has a pending proposal/i);
  assert.equal(postCount, 0);
});

test("proposal submission requires owner approval even when a PPH key is configured", async () => {
  let postCount = 0;
  const fetcher = async (url, options) => {
    if (options.method === "POST") postCount++;
    return json({ id: 201, status: "open", open_for_proposals: true, pricing: "fixed_price", budget: 150, currency: "USD" });
  };
  const registry = new ToolRegistry(undefined, new MemoryOwnerApprovalConsumptionStore());
  registerPeoplePerHourTools(registry, { PPH_API_KEY: "pph-live-key" }, fetcher);
  const input = {
    project_id: 201, description: "A sufficiently detailed and specific proposal.", amount: 120,
    deposit: 30, currency: "USD", unit: "fixed",
    items: [{ description: "Review", cost: 120 }], idempotency_key: "jarvis-pph-operation-0004",
  };
  const result = await registry.execute("marketplace.peopleperhour.proposals.submit", input, {
    grantedScopes: [],
  });
  assert.equal(result.ok, false);
  assert.match(result.error, /permission is not granted/i);
  assert.equal(postCount, 0);
});

test("sandbox credential retries reuse the same idempotency key after an unknown network outcome", async () => {
  const credentialKeys = [];
  let credentialAttempts = 0;
  const client = new PeoplePerHourClient({ PPH_SANDBOX_ENABLED: "true" }, async (url, options) => {
    const path = new URL(url).pathname;
    if (path === "/v3/sandbox/credentials") {
      credentialAttempts += 1;
      credentialKeys.push(options.headers.get("Idempotency-Key"));
      if (credentialAttempts === 1) throw new Error("simulated timeout after request dispatch");
      return json({ token: "sandbox-token-reconciled" });
    }
    if (path === "/v3/sandbox/me") return json({ id: 101, name: "Sandbox Member", currency: "USD" });
    throw new Error("Unexpected sandbox request: " + path);
  });
  await assert.rejects(client.request("GET", "/me"), /idempotency key is retained/i);
  const result = await client.request("GET", "/me");
  assert.equal(result.data.name, "Sandbox Member");
  assert.equal(credentialAttempts, 2);
  assert.equal(credentialKeys[0], credentialKeys[1]);
  assert.match(credentialKeys[0], /^jarvis-pph-[0-9a-f-]{36}$/i);
});

test("sandbox mode obtains a sandbox token and never falls back to the live API", async () => {
  const paths = [];
  const fetcher = async (url, options) => {
    const parsed = new URL(url);
    paths.push(parsed.pathname);
    if (parsed.pathname === "/v3/sandbox/credentials") return json({ token: "sandbox-token-only" });
    if (parsed.pathname === "/v3/sandbox/me") return json({ id: 101, name: "Sandbox Member", currency: "USD" });
    if (parsed.pathname === "/v3/sandbox/me/limits") return json({ requests: 100 });
    if (parsed.pathname === "/v3/sandbox/me/credits") return json({ proposal_credits: 10, featured_proposal_credits: 2 });
    throw new Error("Unexpected sandbox path " + parsed.pathname);
  };
  const registry = new ToolRegistry();
  registerPeoplePerHourTools(registry, { PPH_SANDBOX_ENABLED: "true" }, fetcher);
  const result = await registry.execute("marketplace.peopleperhour.account.status", {}, { grantedScopes: [] });
  assert.equal(result.ok, true);
  assert.equal(result.data.environment, "sandbox");
  assert.equal(paths.every(path => path.startsWith("/v3/sandbox/")), true);
});

test("sandbox upload accepts its documented simulated filename while preserving the reviewed artifact name", async () => {
  const paths = [];
  const client = new PeoplePerHourClient({ PPH_SANDBOX_ENABLED: "true" }, async (url, options) => {
    const path = new URL(url).pathname;
    paths.push(path);
    if (path === "/v3/sandbox/credentials") {
      assert.match(options.headers.get("Idempotency-Key"), /^jarvis-pph-[0-9a-f-]{36}$/i);
      return json({ token: "sandbox-token-123" });
    }
    if (path === "/v3/sandbox/uploads") {
      return json({ id: "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", purpose: "offer", name: "example.jpg" }, 201);
    }
    if (path === "/v3/sandbox/uploads/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa") {
      return json({ id: "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", purpose: "offer", name: "example.jpg",
        expires_at: "2026-01-12T10:00:00Z" });
    }
    throw new Error("Unexpected sandbox upload request: " + path);
  });
  const result = await client.uploadMessageFile("reviewed-artifact.csv", "name,value\\r\\nexample,1", "jarvis-upload-test-0001");
  assert.deepEqual(result, {
    uploadId: "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    filename: "reviewed-artifact.csv",
    metadataReadbackVerified: true,
    purposeVerified: false,
    filenameVerified: false,
    expiryVerified: false,
  });
  assert.deepEqual(paths, ["/v3/sandbox/credentials", "/v3/sandbox/uploads", "/v3/sandbox/uploads/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"]);
});

test("PeoplePerHour upload rejects a provider-returned filename that differs from the reviewed artifact", async () => {
  const client = new PeoplePerHourClient({ PPH_API_KEY: "pph-live-key" }, async (url, options) => {
    assert.equal(new URL(url).pathname, "/v3/uploads");
    assert.equal(options.method, "POST");
    assert.equal(options.headers.get("Idempotency-Key"), "jarvis-upload-test-0001");
    return json({ id: "upload-test-002", purpose: "message", name: "different.csv" }, 201);
  });
  await assert.rejects(
    client.uploadMessageFile("reviewed-artifact.csv", "name,value\\r\\nexample,1", "jarvis-upload-test-0001"),
    /could not be safely confirmed/i,
  );
});

test("PeoplePerHour request refuses every POST that lacks a stable idempotency key", async () => {
  let providerCalls = 0;
  const client = new PeoplePerHourClient({ PPH_API_KEY: "pph-live-key" }, async () => {
    providerCalls += 1;
    return json({});
  });
  await assert.rejects(
    client.request("POST", "/workstreams/301/messages", { body: { text: "message" } }),
    /Every PeoplePerHour POST must use a stable per-operation idempotency key/i,
  );
  assert.equal(providerCalls, 0);
});

test("PeoplePerHour API responses are byte-bounded when Content-Length is absent", async () => {
  const client = new PeoplePerHourClient({ PPH_API_KEY: "pph-live-key" }, async () => {
    const bytes = new TextEncoder().encode("x".repeat(1_048_577));
    const body = new ReadableStream({
      start(controller) {
        controller.enqueue(bytes);
        controller.close();
      },
    });
    return new Response(body, { status: 200 });
  });
  await assert.rejects(
    client.request("GET", "/me"),
    /PeoplePerHour API response exceeded its 1048576-byte limit/i,
  );
});

test("PeoplePerHour API response rejects malformed Content-Length before opening the body", async () => {
  let bodyOpened = false;
  const client = new PeoplePerHourClient({ PPH_API_KEY: "pph-live-key" }, async () => ({
    status: 200,
    ok: true,
    headers: new Headers({ "Content-Length": "not-a-length" }),
    body: {
      getReader() {
        bodyOpened = true;
        throw new Error("body should not be opened");
      },
      async cancel() {},
    },
  }));
  await assert.rejects(
    client.request("GET", "/me"),
    /invalid Content-Length/i,
  );
  assert.equal(bodyOpened, false);
});
test("PeoplePerHour API response Content-Length is rejected before opening an oversized body", async () => {
  let bodyOpened = false;
  const client = new PeoplePerHourClient({ PPH_API_KEY: "pph-live-key" }, async () => ({
    status: 200,
    ok: true,
    headers: new Headers({ "Content-Length": "1048577" }),
    body: {
      getReader() {
        bodyOpened = true;
        throw new Error("body should not be opened");
      },
      async cancel() {},
    },
  }));
  await assert.rejects(
    client.request("GET", "/me"),
    /PeoplePerHour API response exceeded its 1048576-byte limit/i,
  );
  assert.equal(bodyOpened, false);
});

test("PeoplePerHour non-JSON or server-error POST responses require same-key reconciliation", async () => {
  const cases = [
    {
      name: "non-JSON accepted response",
      response: () => new Response("accepted-but-not-json", { status: 201 }),
    },
    {
      name: "server error after a possible side effect",
      response: () => json({ error: "upstream timeout" }, 500),
    },
  ];
  for (const item of cases) {
    let calls = 0;
    const client = new PeoplePerHourClient({ PPH_API_KEY: "pph-live-key" }, async (_url, options) => {
      calls += 1;
      assert.equal(options.headers.get("Idempotency-Key"), "jarvis-pph-proposal-operation-0001");
      return item.response();
    });
    await assert.rejects(
      client.request("POST", "/projects/201/proposals", {
        body: { description: "reviewed proposal" },
        idempotencyKey: "jarvis-pph-proposal-operation-0001",
      }),
      /outcome is unknown.*same idempotency key/i,
      item.name,
    );
    assert.equal(calls, 1, item.name + " must not trigger an automatic retry");
  }
});

test("PeoplePerHour upload non-JSON accepted response requires same stable upload-key reconciliation", async () => {
  let calls = 0;
  const uploadKey = "jarvis-upload-nonjson-operation-0001";
  const client = new PeoplePerHourClient({ PPH_API_KEY: "pph-live-key" }, async (_url, options) => {
    calls += 1;
    assert.equal(options.headers.get("Idempotency-Key"), uploadKey);
    return new Response("upload accepted but body invalid", { status: 201 });
  });
  await assert.rejects(
    client.uploadMessageFile("reviewed-artifact.csv", "name,value\\r\\nexample,1", uploadKey),
    /upload outcome is unknown.*same stable upload idempotency key/i,
  );
  assert.equal(calls, 1);
});

test("PeoplePerHour write responses that cannot be safely read require same-key reconciliation without blocking", async () => {
  const neverCompletingCancelBody = () => ({
    async cancel() {
      return new Promise(() => {});
    },
    getReader() {
      throw new Error("Oversized declared body must be rejected before opening its stream.");
    },
  });

  let requestCalls = 0;
  const requestClient = new PeoplePerHourClient({ PPH_API_KEY: "pph-live-key" }, async () => {
    requestCalls += 1;
    return {
      status: 200,
      ok: true,
      headers: new Headers({ "Content-Length": "1048577" }),
      body: neverCompletingCancelBody(),
    };
  });
  const requestOutcome = await Promise.race([
    requestClient.request("POST", "/workstreams/301/messages", {
      body: { text: "reviewed message" },
      idempotencyKey: "jarvis-pph-message-0001",
    }).then(() => ({ kind: "success" })).catch(error => ({ kind: "error", message: error.message })),
    new Promise(resolve => setTimeout(() => resolve({ kind: "blocked" }), 100)),
  ]);
  assert.equal(requestOutcome.kind, "error");
  assert.match(requestOutcome.message, /outcome is unknown/i);
  assert.match(requestOutcome.message, /same idempotency key/i);
  assert.equal(requestCalls, 1);

  let uploadCalls = 0;
  const uploadClient = new PeoplePerHourClient({ PPH_API_KEY: "pph-live-key" }, async () => {
    uploadCalls += 1;
    return {
      status: 201,
      ok: true,
      headers: new Headers({ "Content-Length": "65537" }),
      body: neverCompletingCancelBody(),
    };
  });
  const uploadOutcome = await Promise.race([
    uploadClient.uploadMessageFile(
      "reviewed-artifact.csv",
      "name,value\\r\\nexample,1",
      "jarvis-upload-operation-0001",
    ).then(() => ({ kind: "success" })).catch(error => ({ kind: "error", message: error.message })),
    new Promise(resolve => setTimeout(() => resolve({ kind: "blocked" }), 100)),
  ]);
  assert.equal(uploadOutcome.kind, "error");
  assert.match(uploadOutcome.message, /upload outcome is unknown/i);
  assert.match(uploadOutcome.message, /same stable upload idempotency key/i);
  assert.equal(uploadCalls, 1);
});

test("WorkStream read separates safe delivery from invoice eligibility", async () => {
  const calls = [];
  const fetcher = async (url, options) => {
    const parsed = new URL(url);
    calls.push({ path: parsed.pathname, method: options.method });
    if (options.method === "GET" && parsed.pathname === "/v3/workstreams/301") {
      return json({ id: 301, project_id: 201, status: "in_progress" });
    }
    if (options.method === "GET" && parsed.pathname === "/v3/projects/201") {
      return json({ id: 201, status: "open", prefunding_required: false, prefunded: false });
    }
    if (options.method === "GET" && parsed.pathname === "/v3/me/invoice-projects") {
      return json([]);
    }
    throw new Error("Unexpected WorkStream read request " + options.method + " " + parsed.pathname);
  };
  const registry = new ToolRegistry();
  registerPeoplePerHourTools(registry, { PPH_API_KEY: "pph-live-key" }, fetcher);
  const result = await registry.execute("marketplace.peopleperhour.workstreams.read", {
    workstream_id: 301,
  }, { grantedScopes: [] });
  assert.equal(result.ok, true);
  assert.equal(result.data.safeToStartOrDeliver, true);
  assert.equal(result.data.invoiceable, false);
  assert.equal(result.data.safeToInvoice, false);
  assert.deepEqual(calls.map(call => call.path), [
    "/v3/workstreams/301",
    "/v3/projects/201",
    "/v3/me/invoice-projects",
  ]);
});

test("owner-approved WorkStream delivery uploads the verified CSV artifact and reconciles the attached message", async () => {
  const calls = [];
  const messageText = "The verified CSV deliverable is attached for review.";
  const filename = "verified-food-business-leads.csv";
  const attachment = { id: "upload-test-001", name: filename };
  const message = { id: 311, workstream_id: 301, text: messageText, attachments: [attachment] };
  const fetcher = async (url, options) => {
    const parsed = new URL(url);
    calls.push({ path: parsed.pathname, options });
    if (options.method === "GET" && parsed.pathname === "/v3/workstreams/301") {
      return json({ id: 301, project_id: 201, status: "in_progress" });
    }
    if (options.method === "GET" && parsed.pathname === "/v3/projects/201") {
      return json({ id: 201, status: "open", prefunding_required: false, prefunded: false, prefunding_review_pending: false });
    }
    if (options.method === "POST" && parsed.pathname === "/v3/uploads") {
      assert.match(options.headers.get("Idempotency-Key"), /^jarvis-upload-[0-9a-f]{64}$/);
      assert.equal(options.body.get("purpose"), "message");
      const file = options.body.get("file");
      assert.equal(file.name, filename);
      assert.equal(file.type, "text/csv");
      assert.equal(await file.text(), "company,website\\r\\nAcme,https://acme.example");
      return json({ id: attachment.id, purpose: "message", name: filename }, 201);
    }
    if (options.method === "GET" && parsed.pathname === "/v3/uploads/" + attachment.id) {
      return json({ id: attachment.id, purpose: "message", name: filename,
        expires_at: new Date(Date.now() + 60_000).toISOString() });
    }
    if (options.method === "POST" && parsed.pathname === "/v3/workstreams/301/messages") {
      assert.deepEqual(JSON.parse(options.body), { text: messageText, upload_ids: [attachment.id] });
      assert.equal(options.headers.get("Idempotency-Key"), "jarvis-pph-delivery-0001");
      return json(message, 201);
    }
    if (options.method === "GET" && parsed.pathname === "/v3/messages/311") {
      return json(message);
    }
    throw new Error("Unexpected delivery request: " + options.method + " " + parsed.pathname);
  };
  const artifactReader = async id => {
    assert.equal(id, "01234567-89ab-4cde-8f01-23456789abcd");
    return {
      filename,
      content: "company,website\\r\\nAcme,https://acme.example",
      contentType: "text/csv; charset=utf-8",
      expiresAt: new Date(Date.now() + 60_000).toISOString(),
    };
  };
  const registry = new ToolRegistry(undefined, new MemoryOwnerApprovalConsumptionStore());
  const deliveryStageReadiness = async () => ({
    capabilities: [
      { id: "marketplace_access", status: "qualified" },
      { id: "owner_authenticated_session", status: "qualified" },
      { id: "owner_delegation_policy", status: "qualified" },
      { id: "dedicated_work_executor", status: "qualified" },
      { id: "artifact_quality_and_delivery", status: "qualified" },
      // Payout qualification is a later lifecycle stage.
    ],
    qualificationAttestation: { status: "verified" },
  });
  registerPeoplePerHourTools(registry, { PPH_API_KEY: "pph-live-key" }, fetcher, artifactReader, deliveryStageReadiness);
  const input = {
    workstream_id: 301,
    artifact_id: "01234567-89ab-4cde-8f01-23456789abcd",
    message: messageText,
    idempotency_key: "jarvis-pph-delivery-0001",
  };
  const name = "marketplace.peopleperhour.deliverables.submit";
  const result = await registry.execute(name, input, {
    grantedScopes: ["owner:approval"],
    ownerApproval: ownerApproval(name, input),
  });
  assert.equal(result.ok, true);
  assert.equal(result.data.delivered, true);
  assert.equal(result.data.messageId, 311);
  assert.equal(result.data.filename, filename);
  assert.equal(calls.filter(call => call.path === "/v3/uploads").length, 1);
  assert.equal(calls.filter(call => call.path === "/v3/uploads/" + attachment.id && call.options.method === "GET").length, 1);
  assert.equal(result.data.uploadMetadataReadbackVerified, true);
  assert.equal(result.data.uploadPurposeVerified, true);
  assert.equal(result.data.uploadFilenameVerified, true);
  assert.equal(result.data.uploadExpiryVerified, true);
  assert.equal(calls.filter(call => call.path === "/v3/workstreams/301/messages" && call.options.method === "POST").length, 1);
});

test("WorkStream delivery does not upload or send when the WorkStream is closed", async () => {
  let uploadCount = 0;
  let messageCount = 0;
  const fetcher = async (url, options) => {
    const parsed = new URL(url);
    if (options.method === "GET" && parsed.pathname === "/v3/workstreams/301") {
      return json({ id: 301, status: "completed", project_id: 201 });
    }
    if (options.method === "POST" && parsed.pathname === "/v3/uploads") uploadCount++;
    if (options.method === "POST" && parsed.pathname === "/v3/workstreams/301/messages") messageCount++;
    return json({});
  };
  const registry = new ToolRegistry(undefined, new MemoryOwnerApprovalConsumptionStore());
  registerPeoplePerHourTools(registry, { PPH_API_KEY: "pph-live-key" }, fetcher, async () => ({
    filename: "verified-leads.csv", content: "company,website\\r\\nAcme,https://acme.example",
    contentType: "text/csv; charset=utf-8", expiresAt: new Date(Date.now() + 60_000).toISOString(),
  }));
  const input = {
    workstream_id: 301,
    artifact_id: "01234567-89ab-4cde-8f01-23456789abcd",
    message: "The CSV is attached.",
    idempotency_key: "jarvis-pph-delivery-0002",
  };
  const name = "marketplace.peopleperhour.deliverables.submit";
  const result = await registry.execute(name, input, {
    grantedScopes: ["owner:approval"], ownerApproval: ownerApproval(name, input),
  });
  assert.equal(result.ok, false);
  assert.match(result.error, /WorkStream is not in progress/i);
  assert.equal(uploadCount, 0);
  assert.equal(messageCount, 0);
});

test("invoice creation requires an active WorkStream, exact owner approval, idempotency and read-back of every line item", async () => {
  const calls = [];
  const invoice = {
    id: 501,
    project_id: 201,
    amount: 120,
    currency: "GBP",
    status: "unpaid",
    paid_at: null,
    released_at: null,
    items: [{
      description: "Food label review",
      unit: "fixed",
      net_amount: 120,
      from_date: "2026-12-01",
      to_date: "2026-12-05",
    }],
  };
  const fetcher = async (url, options) => {
    const parsed = new URL(url);
    calls.push({ path: parsed.pathname, options });
    if (options.method === "GET" && parsed.pathname === "/v3/workstreams/301") {
      return json({ id: 301, project_id: 201, status: "in_progress" });
    }
    if (options.method === "GET" && parsed.pathname === "/v3/projects/201") {
      return json({ id: 201, status: "open", prefunding_required: false, prefunded: false });
    }
    if (options.method === "GET" && parsed.pathname === "/v3/me/invoice-projects") {
      return json([{ project_id: 201 }]);
    }
    if (options.method === "POST" && parsed.pathname === "/v3/workstreams/301/invoices") {
      assert.deepEqual(JSON.parse(options.body), {
        message: "Completed the agreed CSV research.",
        items: [{
          description: "Food label review",
          unit: "fixed",
          net_amount: 120,
          from_date: "2026-12-01",
          to_date: "2026-12-05",
        }],
      });
      assert.equal(options.headers.get("Idempotency-Key"), "jarvis-pph-invoice-0001");
      return json(invoice, 201);
    }
    if (options.method === "GET" && parsed.pathname === "/v3/invoices/501") return json(invoice);
    throw new Error("Unexpected invoice request " + options.method + " " + parsed.pathname);
  };
  const registry = new ToolRegistry(undefined, new MemoryOwnerApprovalConsumptionStore());
  const invoiceStageReadiness = async () => ({
    capabilities: [
      { id: "marketplace_access", status: "qualified" },
      { id: "owner_authenticated_session", status: "qualified" },
      { id: "owner_delegation_policy", status: "qualified" },
      { id: "dedicated_work_executor", status: "qualified" },
      { id: "artifact_quality_and_delivery", status: "qualified" },
      { id: "earnings_and_payout_tracking", status: "qualified" },
      // Payout qualification remains separate from invoice creation.
    ],
    qualificationAttestation: { status: "verified" },
  });
  registerPeoplePerHourTools(registry, { PPH_API_KEY: "pph-live-key" }, fetcher, undefined, invoiceStageReadiness);
  const input = {
    workstream_id: 301,
    message: "Completed the agreed CSV research.",
    items: [{
      description: "Food label review",
      unit: "fixed",
      net_amount: 120,
      from_date: "2026-12-01",
      to_date: "2026-12-05",
    }],
    idempotency_key: "jarvis-pph-invoice-0001",
  };
  const name = "marketplace.peopleperhour.invoices.create";
  const result = await registry.execute(name, input, {
    grantedScopes: ["owner:approval"],
    ownerApproval: ownerApproval(name, input),
  });
  assert.equal(result.ok, true);
  assert.equal(result.data.raised, true);
  assert.equal(result.data.invoiceId, 501);
  assert.equal(result.data.amount, 120);
  assert.equal(result.data.status, "unpaid");
  assert.equal(calls.filter(call => call.options.method === "POST").length, 1);

  const replay = await registry.execute(name, input, {
    grantedScopes: ["owner:approval"],
    ownerApproval: ownerApproval(name, input),
  });
  assert.equal(replay.ok, false);
  assert.match(replay.error, /already consumed/i);
  assert.equal(calls.filter(call => call.options.method === "POST").length, 1);
});

test("invoice creation is blocked until the active funded WorkStream is provider-confirmed invoiceable", async () => {
  let postCount = 0;
  const fetcher = async (url, options) => {
    const parsed = new URL(url);
    if (options.method === "POST") postCount++;
    if (options.method === "GET" && parsed.pathname === "/v3/workstreams/301") {
      return json({ id: 301, project_id: 201, status: "in_progress" });
    }
    if (options.method === "GET" && parsed.pathname === "/v3/projects/201") {
      return json({ id: 201, status: "open", prefunding_required: false, prefunded: false });
    }
    if (options.method === "GET" && parsed.pathname === "/v3/me/invoice-projects") return json([]);
    return json({});
  };
  const registry = new ToolRegistry(undefined, new MemoryOwnerApprovalConsumptionStore());
  registerPeoplePerHourTools(registry, { PPH_API_KEY: "pph-live-key" }, fetcher);
  const input = {
    workstream_id: 301,
    items: [{
      description: "Completed food label review",
      unit: "fixed",
      net_amount: 120,
      from_date: "2026-12-01",
      to_date: "2026-12-05",
    }],
    idempotency_key: "jarvis-pph-invoice-0009",
  };
  const name = "marketplace.peopleperhour.invoices.create";
  const result = await registry.execute(name, input, {
    grantedScopes: ["owner:approval"],
    ownerApproval: ownerApproval(name, input),
  });
  assert.equal(result.ok, false);
  assert.match(result.error, /not list this project as invoiceable/i);
  assert.equal(postCount, 0);
});

test("invoice creation stops when the WorkStream is not active and never submits an invoice", async () => {
  let postCount = 0;
  const fetcher = async (url, options) => {
    const parsed = new URL(url);
    if (options.method === "POST") postCount++;
    if (options.method === "GET" && parsed.pathname === "/v3/workstreams/301") {
      return json({ id: 301, project_id: 201, status: "completed" });
    }
    return json({});
  };
  const registry = new ToolRegistry(undefined, new MemoryOwnerApprovalConsumptionStore());
  registerPeoplePerHourTools(registry, { PPH_API_KEY: "pph-live-key" }, fetcher);
  const input = {
    workstream_id: 301,
    items: [{
      description: "Food label review",
      unit: "fixed",
      net_amount: 120,
      from_date: "2026-12-01",
      to_date: "2026-12-05",
    }],
    idempotency_key: "jarvis-pph-invoice-0002",
  };
  const name = "marketplace.peopleperhour.invoices.create";
  const result = await registry.execute(name, input, {
    grantedScopes: ["owner:approval"],
    ownerApproval: ownerApproval(name, input),
  });
  assert.equal(result.ok, false);
  assert.match(result.error, /WorkStream is not in progress/i);
  assert.equal(postCount, 0);
});

test("invoice creation rejects invalid dates, mixed line units and arithmetic before owner execution", async () => {
  const fetcher = async () => { throw new Error("No network should be called."); };
  const registry = new ToolRegistry(undefined, new MemoryOwnerApprovalConsumptionStore());
  registerPeoplePerHourTools(registry, { PPH_API_KEY: "pph-live-key" }, fetcher);
  const base = {
    workstream_id: 301,
    items: [{
      description: "Food label review",
      unit: "fixed",
      net_amount: 120,
      from_date: "2026-12-01",
      to_date: "2026-12-05",
    }],
    idempotency_key: "jarvis-pph-invoice-0003",
  };
  const name = "marketplace.peopleperhour.invoices.create";
  const invalidDates = await registry.execute(name, {
    ...base, items: [{ ...base.items[0], from_date: "2026-02-30" }],
  }, { grantedScopes: ["owner:approval"] });
  assert.equal(invalidDates.ok, false);
  assert.match(invalidDates.error, /schema validation/i);

  const mixedUnits = await registry.execute(name, {
    ...base, items: [
      base.items[0],
      { description: "Hourly support", unit: "hour", net_amount: 10, from_date: "2026-12-01",
        to_date: "2026-12-05", hours: 1, unit_price: 10 },
    ],
  }, { grantedScopes: ["owner:approval"] });
  assert.equal(mixedUnits.ok, false);
  assert.match(mixedUnits.error, /schema validation/i);

  const incorrectHourlyMath = await registry.execute(name, {
    ...base, items: [{ description: "Hourly support", unit: "hour", net_amount: 10,
      from_date: "2026-12-01", to_date: "2026-12-05", hours: 2, unit_price: 10 }],
  }, { grantedScopes: ["owner:approval"] });
  assert.equal(incorrectHourlyMath.ok, false);
  assert.match(incorrectHourlyMath.error, /schema validation/i);
});

test("proposal preparation creates a review command but performs no external write", async () => {
  const calls = [];
  const fetcher = async (url, options) => {
    const parsed = new URL(url);
    calls.push({ path: parsed.pathname, method: options.method });
    if (options.method === "GET" && parsed.pathname === "/v3/projects/201") {
      return json({
        id: 201, title: "Food label compliance review", status: "open",
        open_for_proposals: true, pricing: "fixed_price", budget: 150, currency: "GBP",
      });
    }
    if (options.method === "GET" && parsed.pathname === "/v3/me/proposals") return json([]);
    if (options.method === "GET" && parsed.pathname === "/v3/me/credits") {
      return json({ proposal_credits: 3, featured_proposal_credits: 1 });
    }
    if (options.method === "POST" && parsed.pathname === "/v3/commission-estimates") {
      assert.match(options.headers.get("Idempotency-Key"), /^jarvis-pph-commission-[0-9a-f]{64}$/);
      assert.deepEqual(JSON.parse(options.body), { project_id: 201, amount: 120, with_vat: true });
      return json({ commission: 9.6, net_amount: 110.4, currency: "GBP" });
    }
    throw new Error("Preparation must not perform write requests.");
  };
  const registry = new ToolRegistry();
  registerPeoplePerHourTools(registry, { PPH_API_KEY: "pph-live-key" }, fetcher);
  const input = {
    project_id: 201,
    description: "I can review the label against the agreed checklist and provide a cited issue log.",
    amount: 120,
    deposit: 30,
    currency: "GBP",
    unit: "fixed",
    items: [{ description: "Label review", cost: 120 }],
  };
  const result = await registry.execute("marketplace.peopleperhour.proposals.prepare", input, { grantedScopes: [] });
  assert.equal(result.ok, true);
  assert.equal(result.data.status, "ready_for_owner_review");
  assert.equal(result.data.externalActionPerformed, false);
  assert.match(result.data.approvalCommand, /^approve tool marketplace\.peopleperhour\.proposals\.submit /);
  const commandInput = JSON.parse(result.data.approvalCommand.slice(result.data.approvalCommand.indexOf("{")));
  assert.deepEqual(commandInput, { ...input, idempotency_key: result.data.idempotencyKey });
  assert.match(commandInput.idempotency_key, /^jarvis-pph-[0-9a-f-]{36}$/i);
  assert.deepEqual(calls, [
    { path: "/v3/projects/201", method: "GET" },
    { path: "/v3/me/proposals", method: "GET" },
    { path: "/v3/me/credits", method: "GET" },
    { path: "/v3/commission-estimates", method: "POST" },
  ]);
});

test("proposal preparation reuses commission estimate idempotency for the same payload", async () => {
  const keys = [];
  const payloads = [];
  const fetcher = async (url, options) => {
    const parsed = new URL(url);
    if (options.method === "GET" && parsed.pathname === "/v3/projects/201") {
      return json({
        id: 201, title: "Food label compliance review", status: "open",
        open_for_proposals: true, pricing: "fixed_price", budget: 150, currency: "GBP",
      });
    }
    if (options.method === "GET" && parsed.pathname === "/v3/me/proposals") return json([]);
    if (options.method === "GET" && parsed.pathname === "/v3/me/credits") {
      return json({ proposal_credits: 3, featured_proposal_credits: 1 });
    }
    if (options.method === "POST" && parsed.pathname === "/v3/commission-estimates") {
      keys.push(options.headers.get("Idempotency-Key"));
      payloads.push(JSON.parse(options.body));
      return json({ commission: 9.6, net_amount: 110.4, currency: "GBP" });
    }
    throw new Error("Unexpected proposal preparation request: " + options.method + " " + parsed.pathname);
  };
  const registry = new ToolRegistry();
  registerPeoplePerHourTools(registry, { PPH_API_KEY: "pph-live-key" }, fetcher);
  const input = {
    project_id: 201,
    description: "I can review the label against the agreed checklist and provide a cited issue log.",
    amount: 120,
    deposit: 30,
    currency: "GBP",
    unit: "fixed",
    items: [{ description: "Label review", cost: 120 }],
  };
  const first = await registry.execute("marketplace.peopleperhour.proposals.prepare", input, { grantedScopes: [] });
  const retry = await registry.execute("marketplace.peopleperhour.proposals.prepare", input, { grantedScopes: [] });
  const changed = await registry.execute(
    "marketplace.peopleperhour.proposals.prepare",
    { ...input, amount: 130, items: [{ description: "Label review", cost: 130 }] },
    { grantedScopes: [] },
  );

  assert.equal(first.ok, true);
  assert.equal(retry.ok, true);
  assert.equal(changed.ok, true);
  assert.equal(keys.length, 3);
  assert.equal(keys[0], keys[1], "identical commission-estimate requests must reuse their provider key");
  assert.notEqual(keys[1], keys[2], "a changed commission-estimate payload must use a different provider key");
  assert.match(keys[0], /^jarvis-pph-commission-[0-9a-f]{64}$/);
  assert.deepEqual(payloads, [
    { project_id: 201, amount: 120, with_vat: true },
    { project_id: 201, amount: 120, with_vat: true },
    { project_id: 201, amount: 130, with_vat: true },
  ]);
});

test("invoice preparation creates an owner-approval command only for a live completed-work WorkStream", async () => {
  const calls = [];
  const fetcher = async (url, options) => {
    const parsed = new URL(url);
    calls.push({ path: parsed.pathname, method: options.method });
    if (options.method === "GET" && parsed.pathname === "/v3/workstreams/301") {
      return json({ id: 301, project_id: 201, title: "Completed research", status: "in_progress", currency: "GBP" });
    }
    if (options.method === "GET" && parsed.pathname === "/v3/projects/201") {
      return json({ id: 201, status: "open", prefunding_required: false, prefunded: false });
    }
    if (options.method === "GET" && parsed.pathname === "/v3/me/invoice-projects") {
      return json([{ project_id: 201, label: "Completed research" }]);
    }
    throw new Error("Invoice preparation must not create an invoice.");
  };
  const registry = new ToolRegistry();
  registerPeoplePerHourTools(registry, { PPH_API_KEY: "pph-live-key" }, fetcher);
  const input = {
    workstream_id: 301,
    message: "Completed the agreed research deliverable.",
    items: [{
      description: "Source-linked business research CSV",
      unit: "fixed",
      net_amount: 85,
      from_date: "2026-12-01",
      to_date: "2026-12-04",
    }],
  };
  const result = await registry.execute("marketplace.peopleperhour.invoices.prepare", input, { grantedScopes: [] });
  assert.equal(result.ok, true);
  assert.equal(result.data.status, "ready_for_owner_review");
  assert.equal(result.data.externalActionPerformed, false);
  assert.equal(result.data.expectedNetAmount, 85);
  assert.match(result.data.approvalCommand, /^approve tool marketplace\.peopleperhour\.invoices\.create /);
  const commandInput = JSON.parse(result.data.approvalCommand.slice(result.data.approvalCommand.indexOf("{")));
  assert.deepEqual(commandInput, { ...input, idempotency_key: result.data.idempotencyKey });
  assert.deepEqual(calls, [
    { path: "/v3/workstreams/301", method: "GET" },
    { path: "/v3/projects/201", method: "GET" },
    { path: "/v3/me/invoice-projects", method: "GET" },
  ]);
});

test("delivery preparation checks the protected CSV and active WorkStream but never uploads or sends", async () => {
  const calls = [];
  const fetcher = async (url, options) => {
    const parsed = new URL(url);
    calls.push({ path: parsed.pathname, method: options.method });
    if (options.method === "GET" && parsed.pathname === "/v3/workstreams/301") {
      return json({ id: 301, project_id: 201, title: "Food lead research", status: "in_progress" });
    }
    if (options.method === "GET" && parsed.pathname === "/v3/projects/201") {
      return json({ id: 201, status: "open", prefunding_required: false, prefunded: false });
    }
    throw new Error("Delivery preparation must not upload or send.");
  };
  const artifactReader = async () => ({
    filename: "verified-food-leads.csv",
    content: "company,website\\r\\nAcme,https://acme.example",
    contentType: "text/csv; charset=utf-8",
    expiresAt: new Date(Date.now() + 60_000).toISOString(),
  });
  const registry = new ToolRegistry();
  registerPeoplePerHourTools(registry, { PPH_API_KEY: "pph-live-key" }, fetcher, artifactReader);
  const input = {
    workstream_id: 301,
    artifact_id: "01234567-89ab-4cde-8f01-23456789abcd",
    message: "The completed source-linked CSV is attached for your review.",
  };
  const result = await registry.execute("marketplace.peopleperhour.deliverables.prepare", input, { grantedScopes: [] });
  assert.equal(result.ok, true);
  assert.equal(result.data.status, "ready_for_owner_review");
  assert.equal(result.data.externalActionPerformed, false);
  assert.equal(result.data.artifact.filename, "verified-food-leads.csv");
  assert.match(result.data.approvalCommand, /^approve tool marketplace\.peopleperhour\.deliverables\.submit /);
  const commandInput = JSON.parse(result.data.approvalCommand.slice(result.data.approvalCommand.indexOf("{")));
  assert.deepEqual(commandInput, { ...input, idempotency_key: result.data.idempotencyKey });
  assert.deepEqual(calls, [
    { path: "/v3/workstreams/301", method: "GET" },
    { path: "/v3/projects/201", method: "GET" },
  ]);
});

test("proposal submission refuses a depleted proposal-credit balance before external POST", async () => {
  let postCount = 0;
  const fetcher = async (url, options) => {
    const parsed = new URL(url);
    if (options.method === "GET" && parsed.pathname === "/v3/projects/201") {
      return json({ id: 201, status: "open", open_for_proposals: true, pricing: "fixed_price", budget: 150, currency: "USD" });
    }
    if (options.method === "GET" && parsed.pathname === "/v3/me/proposals") return json([]);

    if (options.method === "GET" && parsed.pathname === "/v3/me/credits") {
      return json({ proposal_credits: 0, featured_proposal_credits: 0 });
    }
    if (options.method === "POST") postCount++;
    throw new Error("Unexpected request " + options.method + " " + parsed.pathname);
  };
  const registry = new ToolRegistry(undefined, new MemoryOwnerApprovalConsumptionStore());
  registerPeoplePerHourTools(registry, { PPH_API_KEY: "pph-live-key" }, fetcher);
  const input = {
    project_id: 201, description: "A sufficiently detailed and specific proposal.", amount: 120,
    deposit: 30, currency: "USD", unit: "fixed",
    items: [{ description: "Review", cost: 120 }], idempotency_key: "jarvis-pph-operation-0005",
  };
  const name = "marketplace.peopleperhour.proposals.submit";
  const result = await registry.execute(name, input, {
    grantedScopes: ["owner:approval"], ownerApproval: ownerApproval(name, input),
  });
  assert.equal(result.ok, false);
  assert.match(result.error, /no remaining proposal credits/i);
  assert.equal(postCount, 0);
});

test("proposal preparation refuses to create an approval command when credits are depleted", async () => {
  const fetcher = async (url, options) => {
    const parsed = new URL(url);
    if (options.method === "GET" && parsed.pathname === "/v3/projects/201") {
      return json({ id: 201, status: "open", open_for_proposals: true, pricing: "fixed_price", budget: 150, currency: "GBP" });
    }
    if (options.method === "GET" && parsed.pathname === "/v3/me/proposals") return json([]);
    if (options.method === "GET" && parsed.pathname === "/v3/me/credits") {
      return json({ proposal_credits: 0, featured_proposal_credits: 0 });
    }
    if (options.method === "POST" && parsed.pathname === "/v3/commission-estimates") {
      return json({ commission: 9.6, net_amount: 110.4, currency: "GBP" });
    }
    throw new Error("Unexpected request " + options.method + " " + parsed.pathname);
  };
  const registry = new ToolRegistry();
  registerPeoplePerHourTools(registry, { PPH_API_KEY: "pph-live-key" }, fetcher);
  const result = await registry.execute("marketplace.peopleperhour.proposals.prepare", {
    project_id: 201,
    description: "I can review the label against the agreed checklist and provide a cited issue log.",
    amount: 120, deposit: 30, currency: "GBP", unit: "fixed",
    items: [{ description: "Label review", cost: 120 }],
  }, { grantedScopes: [] });
  assert.equal(result.ok, false);
  assert.match(result.error, /no confirmed proposal credits/i);
});


test("PeoplePerHour message upload accepts safe plain-text writing deliverables with text/plain MIME", async () => {
  let uploaded;
  const client = new PeoplePerHourClient({ PPH_API_KEY: "pph-live-key" }, async (url, options) => {
    const path = new URL(url).pathname;
    if (options.method === "POST" && path === "/v3/uploads") {
      const file = options.body.get("file");
      uploaded = { filename: file.name, type: file.type, text: await file.text() };
      return json({ id: "upload-text-001", purpose: "message", name: "completed-essay.txt" }, 201);
    }
    if (options.method === "GET" && path === "/v3/uploads/upload-text-001") {
      return json({ id: "upload-text-001", purpose: "message", name: "completed-essay.txt",
        expires_at: new Date(Date.now() + 60_000).toISOString() });
    }
    throw new Error("Unexpected upload verification request: " + options.method + " " + path);
  });
  const result = await client.uploadMessageFile(
    "completed-essay.txt",
    "A complete essay with a clear opening and conclusion.",
    "jarvis-upload-text-0001",
  );
  assert.deepEqual(result, {
    uploadId: "upload-text-001", filename: "completed-essay.txt",
    metadataReadbackVerified: true, purposeVerified: true, filenameVerified: true, expiryVerified: true,
  });
  assert.deepEqual(uploaded, {
    filename: "completed-essay.txt",
    type: "text/plain",
    text: "A complete essay with a clear opening and conclusion.",
  });
});

test("PeoplePerHour message upload rejects unsupported document extensions and mismatched returned filenames", async () => {
  let calls = 0;
  const client = new PeoplePerHourClient({ PPH_API_KEY: "pph-live-key" }, async () => {
    calls++;
    return json({ id: "upload-text-002", purpose: "message", name: "different.txt" }, 201);
  });
  await assert.rejects(
    client.uploadMessageFile("essay.pdf", "content", "jarvis-upload-text-0002"),
    /safe CSV or TXT/i,
  );
  assert.equal(calls, 0);
  await assert.rejects(
    client.uploadMessageFile("essay.txt", "content", "jarvis-upload-text-0003"),
    /could not be safely confirmed/i,
  );
  assert.equal(calls, 1);
});


test("TXT writing artifact completes the approved PeoplePerHour delivery chain with exact message-resource read-back", async () => {
  const { registerIncomeWritingArtifactTool } = await import("../src/income_writing_artifact_tool.ts");
  const registry = new ToolRegistry(undefined, new MemoryOwnerApprovalConsumptionStore());
  const content = [
    "This opening paragraph establishes the assignment topic and explains the central question in clear, direct language for the intended reader.",
    "The second paragraph develops the main point with relevant context, careful reasoning and a clear connection to the accepted brief.",
    "The third paragraph considers practical implications, distinguishes evidence from interpretation and avoids unsupported claims or invented credentials.",
    "The conclusion brings the argument together, states the key takeaway and acknowledges any remaining uncertainty that the reader should consider. The final section summarizes the agreed deliverable, makes clear what has and has not been established, and gives the client a concise practical next step without overstating certainty or implying that unsupported information has been independently confirmed.",
    "The final section summarizes the agreed deliverable, makes clear what has and has not been established, and gives the client a concise practical next step without overstating certainty or implying that unsupported information has been independently confirmed.",
  ].join("\n\n");
  const artifactId = "123e4567-e89b-42d3-a456-426614174000";
  const artifact = {
    filename: "completed-essay.txt", content,
    contentType: "text/plain; charset=utf-8", expiresAt: new Date(Date.now() + 60_000).toISOString(),
  };
  let upload;
  let sentMessage;
  let postCount = 0;
  registerIncomeWritingArtifactTool(registry, async (_filename, body) => {
    artifact.content = body;
    return {
      id: artifactId, filename: artifact.filename,
      downloadUrl: "https://jarvis.example/v1/artifacts/" + artifactId + "?token=" + "a".repeat(43),
      createdAt: new Date().toISOString(), expiresAt: artifact.expiresAt,
    };
  });
  const writing = await registry.execute("income.writing.artifact.create", {
    title: "Completed Essay", kind: "essay", content,
    provided_reference_urls: ["https://example.org/reference"],
  }, { grantedScopes: [] });
  assert.equal(writing.ok, true, writing.ok ? "" : writing.error);
  assert.equal(writing.data.sourceProvenance.status, "provided_references_only");
  assert.equal(writing.data.sourceProvenance.consultedSources.length, 0);
  assert.match(artifact.content, /References supplied by requester \(not independently consulted\)/);

  const fetcher = async (url, options) => {
    const parsed = new URL(url);
    if (options.method === "GET" && parsed.pathname === "/v3/workstreams/301") {
      return json({ id: 301, project_id: 201, status: "in_progress" });
    }
    if (options.method === "GET" && parsed.pathname === "/v3/projects/201") {
      return json({ id: 201, status: "open", prefunding_required: true, prefunded: true });
    }
    if (options.method === "POST" && parsed.pathname === "/v3/uploads") {
      const file = options.body.get("file");
      upload = { filename: file.name, mime: file.type, content: await file.text() };
      return json({ id: "upload-text-001", purpose: "message", name: file.name }, 201);
    }
    if (options.method === "GET" && parsed.pathname === "/v3/uploads/upload-text-001") {
      return json({ id: "upload-text-001", purpose: "message", name: "completed-essay.txt",
        expires_at: new Date(Date.now() + 60_000).toISOString() });
    }
    if (options.method === "POST" && parsed.pathname === "/v3/workstreams/301/messages") {
      postCount++;
      const body = JSON.parse(options.body);
      sentMessage = {
        id: 401, workstream_id: 301, text: body.text,
        attachments: [{ id: "upload-text-001", name: "completed-essay.txt" }],
      };
      assert.deepEqual(body.upload_ids, ["upload-text-001"]);
      return json({ id: 401 }, 201);
    }
    if (options.method === "GET" && parsed.pathname === "/v3/messages/401") {
      return json(sentMessage);
    }
    throw new Error("Unexpected PeoplePerHour request " + options.method + " " + parsed.pathname);
  };
  registerPeoplePerHourTools(registry, { PPH_API_KEY: "pph-live-key" }, fetcher,
    async id => id === artifactId ? artifact : null);
  const prepared = await registry.execute("marketplace.peopleperhour.deliverables.prepare", {
    workstream_id: 301, artifact_id: artifactId, message: "Please find the completed essay attached.",
  }, { grantedScopes: [] });
  assert.equal(prepared.ok, true, prepared.ok ? "" : prepared.error);
  assert.equal(prepared.data.externalActionPerformed, false);
  assert.match(prepared.data.nextStep, /attached deliverable/i);
  assert.doesNotMatch(prepared.data.nextStep, /attached CSV/i);
  const prefix = "approve tool marketplace.peopleperhour.deliverables.submit ";
  assert.ok(prepared.data.approvalCommand.startsWith(prefix));
  const approvedInput = JSON.parse(prepared.data.approvalCommand.slice(prefix.length));
  const delivered = await registry.execute("marketplace.peopleperhour.deliverables.submit", approvedInput, {
    grantedScopes: ["owner:approval"],
    ownerApproval: ownerApproval("marketplace.peopleperhour.deliverables.submit", approvedInput),
  });
  assert.equal(delivered.ok, true, delivered.ok ? "" : delivered.error);
  assert.equal(delivered.data.delivered, true);
  assert.equal(delivered.data.filename, "completed-essay.txt");
  assert.equal(delivered.data.attachmentLinked, true);
  assert.equal(delivered.data.uploadedContentBytes, new TextEncoder().encode(artifact.content).byteLength);
  assert.equal(delivered.data.remoteContentReadbackVerified, false);
  assert.equal(delivered.data.uploadMetadataReadbackVerified, true);
  assert.equal(upload.filename, "completed-essay.txt");
  assert.equal(upload.mime, "text/plain");
  assert.equal(upload.content, artifact.content);
  assert.equal(sentMessage.text, "Please find the completed essay attached.");
  assert.equal(sentMessage.attachments[0].id, "upload-text-001");
  assert.equal(postCount, 1);
});

test("TXT delivery is blocked before marketplace access without its own qualification", async () => {
  const registry = new ToolRegistry(undefined, new MemoryOwnerApprovalConsumptionStore());
  const artifactId = "123e4567-e89b-42d3-a456-426614174000";
  const artifact = {
    filename: "completed-essay.txt", content: "A completed essay.",
    contentType: "text/plain; charset=utf-8", expiresAt: new Date(Date.now() + 60_000).toISOString(),
  };
  let providerCalls = 0;
  const fetcher = async () => { providerCalls++; return json({}); };
  const readiness = async () => ({
    capabilities: allQualifiedCapabilities.filter(item => item.id !== "writing_artifact_delivery"),
    qualificationAttestation: { status: "verified" },
  });
  registerPeoplePerHourTools(registry, { PPH_API_KEY: "pph-live-key" }, fetcher,
    async () => artifact, readiness);
  const input = {
    workstream_id: 301, artifact_id: artifactId, message: "Completed essay attached.",
    idempotency_key: "jarvis-pph-writing-unqualified-01",
  };
  const result = await registry.execute("marketplace.peopleperhour.deliverables.submit", input, {
    grantedScopes: ["owner:approval"],
    ownerApproval: ownerApproval("marketplace.peopleperhour.deliverables.submit", input),
  });
  assert.equal(result.ok, false);
  assert.match(result.error, /writing_artifact_delivery/);
  assert.equal(providerCalls, 0);
});

test("PeoplePerHour 409 conflicts instruct reconciliation and never trigger an automatic retry", async () => {
  let calls = 0;
  let sentKey;
  const client = new PeoplePerHourClient({ PPH_API_KEY: "pph-live-key" }, async (_url, options) => {
    calls++;
    sentKey = options.headers.get("Idempotency-Key");
    return new Response(JSON.stringify({ title: "Idempotency conflict" }), {
      status: 409, headers: { "Content-Type": "application/problem+json" },
    });
  });
  const key = "jarvis-pph-message-conflict-01";
  await assert.rejects(
    client.request("POST", "/workstreams/301/messages", {
      body: { text: "Completed deliverable attached." }, idempotencyKey: key,
    }),
    /reconcile the previous operation.*if this was a write, keep its original idempotency key/i,
  );
  assert.equal(calls, 1);
  assert.equal(sentKey, key);
});

test("PeoplePerHour 429 surfaces Retry-After and does not retry behind the owner's back", async () => {
  let calls = 0;
  const client = new PeoplePerHourClient({ PPH_API_KEY: "pph-live-key" }, async () => {
    calls++;
    return new Response(JSON.stringify({ title: "Rate limit exceeded" }), {
      status: 429,
      headers: { "Content-Type": "application/problem+json", "Retry-After": "11" },
    });
  });
  await assert.rejects(
    client.request("GET", "/projects/201"),
    /Retry after 11 seconds/i,
  );
  assert.equal(calls, 1);
});

test("PeoplePerHour 5xx POST outcomes remain ambiguous and are never blindly retried", async () => {
  let calls = 0;
  let sentKey;
  const client = new PeoplePerHourClient({ PPH_API_KEY: "pph-live-key" }, async (_url, options) => {
    calls++;
    sentKey = options.headers.get("Idempotency-Key");
    return new Response(JSON.stringify({ title: "Temporary upstream failure" }), {
      status: 503, headers: { "Content-Type": "application/problem+json" },
    });
  });
  const key = "jarvis-pph-message-ambiguous-01";
  await assert.rejects(
    client.request("POST", "/workstreams/301/messages", {
      body: { text: "Completed deliverable attached." }, idempotencyKey: key,
    }),
    /outcome is unknown.*reconcile it using the same idempotency key/i,
  );
  assert.equal(calls, 1);
  assert.equal(sentKey, key);
});


test("PeoplePerHour upload handle must pass exact metadata and expiry read-back before it can be delivered", async () => {
  let calls = 0;
  const client = new PeoplePerHourClient({ PPH_API_KEY: "pph-live-key" }, async (url, options) => {
    calls++;
    const path = new URL(url).pathname;
    if (options.method === "POST" && path === "/v3/uploads") {
      return json({ id: "upload-meta-001", purpose: "message", name: "checked.txt" }, 201);
    }
    if (options.method === "GET" && path === "/v3/uploads/upload-meta-001") {
      return json({ id: "upload-meta-001", purpose: "message", name: "checked.txt",
        expires_at: new Date(Date.now() - 1).toISOString() });
    }
    throw new Error("Unexpected request " + options.method + " " + path);
  });
  await assert.rejects(
    client.uploadMessageFile("checked.txt", "A valid text attachment.", "jarvis-upload-meta-0001"),
    /metadata read-back could not confirm/i,
  );
  assert.equal(calls, 2);
});


test("WorkStream delivery fails closed without sending a message when upload metadata read-back is invalid", async () => {
  const registry = new ToolRegistry(undefined, new MemoryOwnerApprovalConsumptionStore());
  const artifactId = "01234567-89ab-4cde-8f01-23456789abcd";
  const artifact = {
    filename: "reviewed.txt",
    content: "A completed deliverable with verified local content.",
    contentType: "text/plain; charset=utf-8",
    expiresAt: new Date(Date.now() + 60_000).toISOString(),
  };
  let messagePosts = 0;
  const fetcher = async (url, options) => {
    const path = new URL(url).pathname;
    if (options.method === "GET" && path === "/v3/workstreams/301") {
      return json({ id: 301, project_id: 201, status: "in_progress" });
    }
    if (options.method === "GET" && path === "/v3/projects/201") {
      return json({ id: 201, status: "open", prefunding_required: false, prefunded: false });
    }
    if (options.method === "POST" && path === "/v3/uploads") {
      return json({ id: "upload-meta-fail-001", purpose: "message", name: "reviewed.txt" }, 201);
    }
    if (options.method === "GET" && path === "/v3/uploads/upload-meta-fail-001") {
      return json({ id: "upload-meta-fail-001", purpose: "message", name: "reviewed.txt",
        expires_at: new Date(Date.now() - 1).toISOString() });
    }
    if (options.method === "POST" && path === "/v3/workstreams/301/messages") {
      messagePosts++;
      return json({ id: 401 }, 201);
    }
    throw new Error("Unexpected request " + options.method + " " + path);
  };
  const readiness = async () => ({
    capabilities: [
      { id: "marketplace_access", status: "qualified" },
      { id: "owner_authenticated_session", status: "qualified" },
      { id: "owner_delegation_policy", status: "qualified" },
      { id: "dedicated_work_executor", status: "qualified" },
      { id: "artifact_quality_and_delivery", status: "qualified" },
      { id: "writing_artifact_delivery", status: "qualified" },
    ],
    qualificationAttestation: { status: "verified" },
  });
  registerPeoplePerHourTools(registry, { PPH_API_KEY: "pph-live-key" }, fetcher,
    async id => id === artifactId ? artifact : null, readiness);
  const input = {
    workstream_id: 301,
    artifact_id: artifactId,
    message: "The completed writing deliverable is attached.",
    idempotency_key: "jarvis-pph-upload-metadata-fail-01",
  };
  const name = "marketplace.peopleperhour.deliverables.submit";
  const result = await registry.execute(name, input, {
    grantedScopes: ["owner:approval"],
    ownerApproval: ownerApproval(name, input),
  });
  assert.equal(result.ok, false);
  assert.match(result.error, /upload metadata read-back could not confirm/i);
  assert.equal(messagePosts, 0);
});
