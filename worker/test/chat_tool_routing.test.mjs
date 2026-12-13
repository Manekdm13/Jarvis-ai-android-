import test from "node:test";
import assert from "node:assert/strict";
import worker from "../src/index.ts";

function environment() {
  return {
    CHAT_LIMITER: { limit: async () => ({ success: true }) },
  };
}

async function postChat(message, env = environment()) {
  const request = new Request("https://gateway.test/v1/chat", {
    method: "POST",
    headers: { "Content-Type": "application/json", "CF-Connecting-IP": "192.0.2.10" },
    body: JSON.stringify({ message }),
  });
  return worker.fetch(request, env);
}

async function withMockFetch(responses, run) {
  const originalFetch = globalThis.fetch;
  let calls = 0;
  globalThis.fetch = async () => {
    const value = responses[Math.min(calls++, responses.length - 1)];
    return new Response(JSON.stringify(value), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    });
  };
  try {
    await run(() => calls);
  } finally {
    globalThis.fetch = originalFetch;
  }
}

test("POST /v1/chat executes explicit calculator commands through the registered tool router", async () => {
  const response = await postChat("calculate (12 + 8) * 2.5");
  assert.equal(response.status, 200);
  const body = await response.json();
  assert.equal(body.reply, "(12 + 8) * 2.5 = 50");
  assert.equal(body.provider, "jarvis-tool");
  assert.equal(body.strategy, "registered-tool");
  assert.equal(body.tool.tool, "math.calculate");
  assert.equal(body.tool.attempts, 1);
});

test("calculator command failures are reported without evaluating arbitrary code", async () => {
  const response = await postChat("compute 1 / 0");
  assert.equal(response.status, 200);
  const body = await response.json();
  assert.match(body.reply, /Division by zero/);
  assert.equal(body.provider, "jarvis-tool");
});

test("ordinary chat messages remain on the AI-provider path", async () => {
  const response = await postChat("Hello JARVIS");
  assert.equal(response.status, 503);
  const body = await response.json();
  assert.match(body.error, /No AI provider is configured/);
});

test("model can select the allowlisted calculator for natural-language arithmetic", async () => {
  const proposal = {
    choices: [{ message: { content: JSON.stringify({
      tool: "math.calculate",
      input: { expression: "(12 + 8) * 2.5" },
    }) } }],
    model: "fixture-selector",
  };
  await withMockFetch([proposal], async (calls) => {
    const env = { ...environment(), GROQ_API_KEY: "fixture-key", GROQ_MODEL: "fixture-model" };
    const response = await postChat("What is twelve plus eight, multiplied by two point five?", env);
    assert.equal(response.status, 200);
    const body = await response.json();
    assert.equal(body.reply, "(12 + 8) * 2.5 = 50");
    assert.equal(body.strategy, "model-selected-registered-tool");
    assert.equal(body.selectionProvider, "groq");
    assert.equal(body.tool.tool, "math.calculate");
    assert.equal(calls(), 1);
  });
});

test("model-proposed unregistered tools are never executed and ordinary chat remains available", async () => {
  const invalidProposal = {
    choices: [{ message: { content: JSON.stringify({
      tool: "device.send_message",
      input: { recipient: "someone", text: "hello" },
    }) } }],
    model: "fixture-selector",
  };
  const normalAnswer = {
    choices: [{ message: { content: "I can help draft a message, but I cannot send it here." } }],
    model: "fixture-answer",
  };
  await withMockFetch([invalidProposal, normalAnswer], async (calls) => {
    const env = { ...environment(), GROQ_API_KEY: "fixture-key", GROQ_MODEL: "fixture-model" };
    const response = await postChat("What is 5 plus 7? Also send a message.", env);
    assert.equal(response.status, 200);
    const body = await response.json();
    assert.equal(body.reply, "I can help draft a message, but I cannot send it here.");
    assert.equal(body.strategy, "task-aware-free-first");
    assert.equal(calls(), 2);
  });
});

test("model-selected calculator still rejects executable code as an expression", async () => {
  const proposal = {
    choices: [{ message: { content: JSON.stringify({
      tool: "math.calculate",
      input: { expression: "process.exit()" },
    }) } }],
    model: "fixture-selector",
  };
  await withMockFetch([proposal], async () => {
    const env = { ...environment(), GROQ_API_KEY: "fixture-key", GROQ_MODEL: "fixture-model" };
    const response = await postChat("Please calculate this expression: 9 + 3", env);
    assert.equal(response.status, 200);
    const body = await response.json();
    assert.equal(body.provider, "jarvis-tool");
    assert.match(body.reply, /Expected a number/);
    assert.equal(body.strategy, "model-selected-registered-tool");
  });
});

test("model declines unsupported actions when the registered catalog has no matching tool", async () => {
  const noTool = {
    choices: [{ message: { content: JSON.stringify({ tool: null, input: null }) } }],
    model: "fixture-selector",
  };
  const normalAnswer = {
    choices: [{ message: { content: "I can research that once a search tool is enabled." } }],
    model: "fixture-answer",
  };
  await withMockFetch([noTool, normalAnswer], async (calls) => {
    const env = { ...environment(), GROQ_API_KEY: "fixture-key", GROQ_MODEL: "fixture-model" };
    const response = await postChat("Search the web for the latest food safety guidance.", env);
    assert.equal(response.status, 200);
    const body = await response.json();
    assert.equal(body.reply, "I can research that once a search tool is enabled.");
    assert.equal(body.strategy, "task-aware-free-first");
    assert.equal(calls(), 2);
  });
});


test("chat routes natural-language food formulation calculations through the registered specialist", async () => {
  const proposal = {
    choices: [{ message: { content: JSON.stringify({
      tool: "food.calculate",
      input: { operation: "mass_fraction_percent", ingredientMass: 25, totalMass: 500 },
    }) } }],
    model: "fixture-food-specialist-selector",
  };
  await withMockFetch([proposal], async (calls) => {
    const env = { ...environment(), GROQ_API_KEY: "fixture-key", GROQ_MODEL: "fixture-model" };
    const response = await postChat("What percentage of a 500 kg batch is 25 kg of ingredient?", env);
    assert.equal(response.status, 200);
    const body = await response.json();
    assert.match(body.reply, /Food Science calculation/);
    assert.match(body.reply, /5 %/);
    assert.match(body.reply, /does not establish food safety/);
    assert.equal(body.strategy, "model-selected-registered-tool");
    assert.equal(body.tool.tool, "food.calculate");
    assert.equal(body.tool.attempts, 1);
    assert.equal(calls(), 1);
  });
});
