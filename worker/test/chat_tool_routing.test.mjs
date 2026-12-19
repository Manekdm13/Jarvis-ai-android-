import test from "node:test";
import assert from "node:assert/strict";
import worker from "../src/index.ts";

function environment() {
  return {
    CHAT_LIMITER: { limit: async () => ({ success: true }) },
  };
}

async function postChat(message, env = environment(), executionMode = null) {
  const request = new Request("https://gateway.test/v1/chat", {
    method: "POST",
    headers: { "Content-Type": "application/json", "CF-Connecting-IP": "192.0.2.10" },
    body: JSON.stringify({ message, ...(executionMode ? { executionMode } : {}) }),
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
  assert.match(body.reply, /\(12 \+ 8\) \* 2\.5 = 50/);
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

test("direct-model execution mode bypasses registered-tool planning for strict patch generation", async () => {
  const rawPatchReply = JSON.stringify({ summary: "Add a tested improvement", patch: "" });
  const providerReply = { choices: [{ message: { content: rawPatchReply } }], model: "fixture-direct-model" };
  await withMockFetch([providerReply], async (calls) => {
    const env = { ...environment(), GROQ_API_KEY: "fixture-key", GROQ_MODEL: "fixture-model" };
    const response = await postChat(
      "Implement one bounded code change and return only JSON with summary and patch fields. Include a unified diff hunk like @@ -1 +1 @@ in the patch.",
      env,
      "direct_model",
    );
    assert.equal(response.status, 200);
    const body = await response.json();
    assert.equal(body.reply, rawPatchReply);
    assert.equal(body.strategy, "direct-model");
    assert.equal(body.executionMode, "direct_model");
    assert.equal(calls(), 1, "direct mode must not call the Brain tool-planning pass");
  });
});

test("unsupported execution modes are rejected", async () => {
  const response = await postChat("Hello", environment(), "execute_anything");
  assert.equal(response.status, 400);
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
    assert.match(body.reply, /\(12 \+ 8\) \* 2\.5 = 50/);
    assert.equal(body.strategy, "brain-multi-tool-mission");
    assert.equal(body.selectionProvider, "groq");
    assert.equal(body.mission.results[0].provenance.tool, "math.calculate");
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
    assert.equal(body.strategy, "brain-multi-tool-mission");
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

test("web search is not advertised or executed when the browser binding is absent", async () => {
  const proposedSearch = {
    choices: [{ message: { content: JSON.stringify({
      tool: "web.search",
      input: { query: "latest food safety guidance" },
    }) } }],
    model: "fixture-selector",
  };
  const normalAnswer = {
    choices: [{ message: { content: "Live web search is not configured on this gateway." } }],
    model: "fixture-answer",
  };
  await withMockFetch([proposedSearch, normalAnswer], async (calls) => {
    const env = { ...environment(), GROQ_API_KEY: "fixture-key", GROQ_MODEL: "fixture-model" };
    const response = await postChat("Search the web for the latest food safety guidance.", env);
    assert.equal(response.status, 200);
    const body = await response.json();
    assert.equal(body.reply, "Live web search is not configured on this gateway.");
    assert.equal(body.strategy, "task-aware-free-first");
    assert.equal(calls(), 2);
  });
});

test("chat endpoint executes a model-planned two-step mission through the central Brain kernel", async () => {
  const plan = {
    choices: [{ message: { content: JSON.stringify({
      steps: [
        { tool: "math.calculate", input: { expression: "2 + 3" } },
        { tool: "math.calculate", input: { expression: "4 + 5" } },
      ],
    }) } }],
    model: "fixture-mission-planner",
  };
  await withMockFetch([plan], async (calls) => {
    const env = { ...environment(), GROQ_API_KEY: "fixture-key", GROQ_MODEL: "fixture-model" };
    const response = await postChat("Calculate 2 plus 3, then calculate 4 plus 5.", env);
    assert.equal(response.status, 200);
    const body = await response.json();
    assert.match(body.reply, /completed the registered tool mission/);
    assert.match(body.reply, /2 \+ 3 = 5/);
    assert.match(body.reply, /4 \+ 5 = 9/);
    assert.equal(body.strategy, "brain-multi-tool-mission");
    assert.equal(body.mission.completed, true);
    assert.equal(body.mission.plannedSteps, 2);
    assert.deepEqual(body.mission.results.map((step) => step.tool), ["math.calculate", "math.calculate"]);
    assert.ok(body.mission.results.every((step) => step.ok && step.provenance.requestId));
    assert.equal(calls(), 1);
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
    assert.match(body.reply, / = 5 %/);
    assert.equal(body.strategy, "brain-multi-tool-mission");
    assert.equal(body.mission.completed, true);
    assert.equal(body.mission.plannedSteps, 1);
    assert.equal(body.mission.results[0].tool, "food.calculate");
    assert.equal(body.mission.results[0].ok, true);
    assert.ok(body.mission.results[0].provenance.requestId);
    assert.equal(calls(), 1);
  });
});


test("chat turns real-world execution requests into an explicit capability assessment", async () => {
  const proposal = {
    choices: [{ message: { content: JSON.stringify({ steps: [{
      tool: "capabilities.assess",
      input: { goal: "Install Upwork, create an account, find clients, submit work and receive payment" },
    }] }) } }],
    model: "fixture-capability-gap-selector",
  };
  await withMockFetch([proposal], async (calls) => {
    const env = { ...environment(), GROQ_API_KEY: "fixture-key", GROQ_MODEL: "fixture-model" };
    const response = await postChat("Jarvis, help me install Upwork, find clients, deliver work and receive payments.", env);
    assert.equal(response.status, 200);
    const body = await response.json();
    assert.equal(body.strategy, "brain-multi-tool-mission");
    assert.equal(body.mission.completed, true);
    assert.equal(body.mission.results[0].tool, "capabilities.assess");
    assert.equal(body.mission.results[0].ok, true);
    assert.equal(body.capabilityAssessment.goal, "Install Upwork, create an account, find clients, submit work and receive payment");
    assert.deepEqual(body.capabilityAssessment.capabilityGaps.map((item) => item.capability), [
      "Android app acquisition",
      "External account lifecycle",
      "Freelance marketplace workflow",
      "External deliverable submission",
      "Financial account and payout workflow",
    ]);
    assert.match(body.reply, /Android app acquisition/);
    assert.match(body.reply, /Freelance marketplace workflow/);
    assert.match(body.reply, /Financial account and payout workflow/);
    assert.match(body.reply, /no external action performed/i);
    assert.equal(calls(), 1);
  });
});
