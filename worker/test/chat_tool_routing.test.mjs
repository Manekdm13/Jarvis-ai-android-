import test from "node:test";
import assert from "node:assert/strict";
import worker from "../src/index.ts";

function environment() {
  return {
    CHAT_LIMITER: { limit: async () => ({ success: true }) },
  };
}

async function postChat(message) {
  const request = new Request("https://gateway.test/v1/chat", {
    method: "POST",
    headers: { "Content-Type": "application/json", "CF-Connecting-IP": "192.0.2.10" },
    body: JSON.stringify({ message }),
  });
  return worker.fetch(request, environment());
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
