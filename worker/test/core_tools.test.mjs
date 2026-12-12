import test from "node:test";
import assert from "node:assert/strict";
import { ToolRegistry } from "../src/tool_registry.ts";
import { registerCoreTools } from "../src/core_tools.ts";
import { BrainToolRouter } from "../src/tool_router.ts";

function createRouter() {
  const registry = new ToolRegistry();
  registerCoreTools(registry);
  return new BrainToolRouter(registry, ["math.calculate"]);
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
  assert.equal(extractExplicitMathExpression("calculate what percentage of a 500 kg batch is 25 kg?"), null);
  assert.equal(extractExplicitMathExpression("calculate " + "1+".repeat(120)), null);
});
