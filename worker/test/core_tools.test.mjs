import test from "node:test";
import assert from "node:assert/strict";
import { ToolRegistry } from "../src/tool_registry.ts";
import { registerCoreTools } from "../src/core_tools.ts";
import { BrainToolRouter } from "../src/tool_router.ts";

function createRouter(webSearch) {
  const registry = new ToolRegistry();
  registerCoreTools(registry, webSearch);
  return new BrainToolRouter(registry, registry.list().map((tool) => tool.name));
}

test("core calculator tool executes through Brain routing without elevated permissions", async () => {
  const router = createRouter();
  const result = await router.route(
    { tool: "math.calculate", input: { expression: "(12 + 8) * 2.5" } },
    { grantedScopes: [], requestId: "calc-1" },
  );
  assert.equal(result.routed, true);
  assert.equal(result.result.ok, true);
  assert.deepEqual(result.result.data, { expression: "(12 + 8) * 2.5", result: 50 });
  assert.equal(result.result.provenance.requestId, "calc-1");
});

test("calculator rejects division by zero and malformed expressions", async () => {
  const router = createRouter();
  for (const expression of ["1 / 0", "2 +", "1; process.exit()", "Infinity", "2 ** 4"]) {
    const result = await router.route(
      { tool: "math.calculate", input: { expression } },
      { grantedScopes: [] },
    );
    assert.equal(result.routed, true);
    assert.equal(result.result.ok, false);
  }
});

test("calculator rejects oversized and non-string input", async () => {
  const router = createRouter();
  const long = await router.route(
    { tool: "math.calculate", input: { expression: "1+".repeat(101) } },
    { grantedScopes: [] },
  );
  const wrongType = await router.route(
    { tool: "math.calculate", input: { expression: 5 } },
    { grantedScopes: [] },
  );
  assert.equal(long.routed, true);
  assert.equal(long.result.ok, false);
  assert.equal(wrongType.routed, true);
  assert.equal(wrongType.result.ok, false);
});


import { extractExplicitMathExpression } from "../src/core_tools.ts";

test("only explicit calculator commands are intercepted from ordinary chat", () => {
  assert.equal(extractExplicitMathExpression("calculate (2 + 3) * 4"), "(2 + 3) * 4");
  assert.equal(extractExplicitMathExpression("  COMPUTE 12 / 3? "), "12 / 3");
  assert.equal(extractExplicitMathExpression("What is the weather today?"), null);
  assert.equal(extractExplicitMathExpression("Please explain arithmetic"), null);
  assert.equal(extractExplicitMathExpression("calculate " + "1+".repeat(120)), null);
});


test("read-only web search is registered only when a trusted browser adapter is supplied", async () => {
  const withoutBrowser = new ToolRegistry();
  registerCoreTools(withoutBrowser);
  assert.deepEqual(withoutBrowser.list().map((tool) => tool.name), ["math.calculate"]);

  const withBrowser = new ToolRegistry();
  registerCoreTools(withBrowser, async (query) => ({ query, results: [] }));
  assert.deepEqual(withBrowser.list().map((tool) => tool.name), ["math.calculate", "web.search"]);
});

test("Brain routes web search through the trusted adapter and returns source-bearing results", async () => {
  let observedQuery = "";
  let observedSignal;
  const router = createRouter(async (query, signal) => {
    observedQuery = query;
    observedSignal = signal;
    return {
      query,
      results: [
        { title: "Food safety guidance", url: "https://example.org/food-safety", snippet: "Official guidance." },
        { title: "Invalid insecure result", url: "http://example.org/insecure", snippet: "Must be filtered." },
        { title: "Invalid credential URL", url: "https://user:pass@example.org/private", snippet: "Must be filtered." },
      ],
    };
  });
  const result = await router.route(
    { tool: "web.search", input: { query: "latest food safety guidance" } },
    { grantedScopes: [], requestId: "search-1" },
  );
  assert.equal(result.routed, true);
  assert.equal(result.tool, "web.search");
  assert.equal(result.result.ok, true);
  assert.equal(observedQuery, "latest food safety guidance");
  assert.equal(observedSignal instanceof AbortSignal, true);
  assert.deepEqual(result.result.data.results, [
    { title: "Food safety guidance", url: "https://example.org/food-safety", snippet: "Official guidance." },
  ]);
  assert.equal(result.result.provenance.requestId, "search-1");
});

test("web search rejects malformed, oversized, and undeclared input fields before browsing", async () => {
  let calls = 0;
  const router = createRouter(async (query) => {
    calls += 1;
    return { query, results: [] };
  });
  for (const input of [
    {},
    { query: "x" },
    { query: "valid search", admin: true },
    { query: "q".repeat(301) },
    { query: 42 },
  ]) {
    const result = await router.route(
      { tool: "web.search", input },
      { grantedScopes: [] },
    );
    assert.equal(result.routed, true);
    assert.equal(result.result.ok, false);
  }
  assert.equal(calls, 0);
});
