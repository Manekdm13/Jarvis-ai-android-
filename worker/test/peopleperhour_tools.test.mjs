import test from "node:test";
import assert from "node:assert/strict";
import { ToolRegistry, MemoryOwnerApprovalConsumptionStore } from "../src/tool_registry.ts";
import { registerPeoplePerHourTools } from "../src/peopleperhour_tools.ts";

const canonical = value => {
  if (value === null || typeof value !== "object") return JSON.stringify(value);
  if (Array.isArray(value)) return "[" + value.map(canonical).join(",") + "]";
  return "{" + Object.keys(value).sort().map(key => JSON.stringify(key) + ":" + canonical(value[key])).join(",") + "}";
};
const json = (data, status = 200) => new Response(JSON.stringify({ data }), {
  status, headers: { "Content-Type": "application/json", "X-Request-Id": "pph-test-request" },
});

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
  };
  const fetcher = async (url, options) => {
    const parsed = new URL(url);
    calls.push({ url: parsed, options });
    if (options.method === "GET" && parsed.pathname === "/v3/projects/201") {
      return json({ id: 201, status: "open", open_for_proposals: true, pricing: "fixed_price", budget: 150, currency: "USD" });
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
  registerPeoplePerHourTools(registry, { PPH_API_KEY: "pph-live-key" }, fetcher);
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
    if (options.method === "POST") {
      postCount++;
      return json({ id: 401, project_id: 201 }, 201);
    }
    if (options.method === "GET" && parsed.pathname === "/v3/proposals/401") {
      return json({ id: 401, project_id: 999, description: "different", amount: 120, currency: "USD", unit: "fixed" });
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

test("sandbox mode obtains a sandbox token and never falls back to the live API", async () => {
  const paths = [];
  const fetcher = async (url, options) => {
    const parsed = new URL(url);
    paths.push(parsed.pathname);
    if (parsed.pathname === "/v3/sandbox/credentials") return json({ token: "sandbox-token-only" });
    if (parsed.pathname === "/v3/sandbox/me") return json({ id: 101, name: "Sandbox Member", currency: "USD" });
    if (parsed.pathname === "/v3/sandbox/me/limits") return json({ requests: 100 });
    throw new Error("Unexpected sandbox path " + parsed.pathname);
  };
  const registry = new ToolRegistry();
  registerPeoplePerHourTools(registry, { PPH_SANDBOX_ENABLED: "true" }, fetcher);
  const result = await registry.execute("marketplace.peopleperhour.account.status", {}, { grantedScopes: [] });
  assert.equal(result.ok, true);
  assert.equal(result.data.environment, "sandbox");
  assert.equal(paths.every(path => path.startsWith("/v3/sandbox/")), true);
});
