import test from "node:test";
import assert from "node:assert/strict";
import worker from "../src/index.ts";

const limiterCalls = [];
const limiter = { limit: async ({ key }) => { limiterCalls.push(key); return { success: true }; } };
const authKeys = await crypto.subtle.generateKey({ name: "ECDSA", namedCurve: "P-256" }, true, ["sign", "verify"]);
const authPublicJwk = await crypto.subtle.exportKey("jwk", authKeys.publicKey);
const usedNonces = new Set();
const authDb = {
  prepare(sql) {
    let values = [];
    return {
      bind(...args) { values = args; return this; },
      async first() {
        if (sql.includes("SELECT device_id, revoked_at FROM devices")) return { device_id: values[0], revoked_at: null };
        if (sql.includes("SELECT public_key_jwk FROM device_app_keys")) return { public_key_jwk: JSON.stringify(authPublicJwk) };
        return null;
      },
      async run() {
        if (sql.includes("INSERT INTO device_dispatch_nonces")) {
          const key = values[0] + ":" + values[1];
          if (usedNonces.has(key)) throw new Error("duplicate nonce");
          usedNonces.add(key);
        }
        return { success: true };
      }
    };
  },
  async batch(statements) { const results = []; for (const statement of statements) results.push(await statement.run()); return results; }
};
const env = (extra = {}) => ({
  DEVICE_DB: authDb,
  JARVIS_AI_KEY: "test-gemini-key",
  GROQ_API_KEY: "test-groq-key",
  WORKERS_AI_ENABLED: "true",
  AI: { run: async () => ({ response: "Workers AI test" }) },
  CHAT_LIMITER: limiter,
  ...extra
});
const request = (body, bearer = null) => new Request("https://jarvis.example/v1/chat", {
  method: "POST",
  headers: { "Content-Type": "application/json", ...(bearer ? { Authorization: `Bearer ${bearer}` } : {}), "CF-Connecting-IP": "203.0.113.10" },
  body: JSON.stringify(body)
    });
const response = (data, status = 200) => new Response(JSON.stringify(data), { status });
const realWorkerFetch = worker.fetch.bind(worker);
const gatewayFetch = async (request, bindings) => {
  const url = new URL(request.url);
  if (["/v1/chat", "/v1/web-agent", "/v1/tts", "/v1/food/calculate"].includes(url.pathname)) {
    const body = request.method === "GET" ? "" : await request.clone().text();
    const timestamp = String(Date.now());
    const nonce = Buffer.from(crypto.getRandomValues(new Uint8Array(24))).toString("base64url");
    const hash = Buffer.from(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(body))).toString("hex");
    const canonical = [timestamp, nonce, request.method.toUpperCase(), url.pathname + url.search, hash].join(".");
    const signature = Buffer.from(await crypto.subtle.sign({ name: "ECDSA", hash: "SHA-256" }, authKeys.privateKey, new TextEncoder().encode(canonical))).toString("base64url");
    const headers = new Headers(request.headers);
    headers.set("X-Jarvis-Device-Id", "android-ci-device");
    headers.set("X-Jarvis-Timestamp", timestamp);
    headers.set("X-Jarvis-Nonce", nonce);
    headers.set("X-Jarvis-Signature", signature);
    request = new Request(request, { headers });
  }
  return realWorkerFetch(request, { ...bindings, DEVICE_DB: bindings.DEVICE_DB || authDb });
};

test("natural TTS endpoint keeps Gemini credentials server-side and returns audio", async () => {
  const original = globalThis.fetch;
  let capturedUrl = "";
  let capturedHeaders;
  let capturedBody;
  globalThis.fetch = async (url, init) => {
    capturedUrl = String(url);
    capturedHeaders = new Headers(init?.headers);
    capturedBody = JSON.parse(String(init?.body || "{}"));
    return response({ candidates: [{ content: { parts: [{ inlineData: { mimeType: "audio/pcm;rate=24000", data: "AQIDBA==" } }] } }] });
  };
  limiterCalls.length = 0;
  try {
    const res = await gatewayFetch(new Request("https://jarvis.example/v1/tts", {
      method: "POST",
      headers: { "Content-Type": "application/json", "CF-Connecting-IP": "203.0.113.10" },
      body: JSON.stringify({ text: "Hello, I'm JARVIS.", voice: "Achird" })
    }), env());
    const data = await res.json();
    assert.equal(res.status, 200);
    assert.equal(data.audioBase64, "AQIDBA==");
    assert.equal(data.mimeType, "audio/pcm;rate=24000");
    assert.equal(data.voice, "Achird");
    assert.equal(capturedUrl, "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.8-flash-lite-tts:generateContent");
    assert.equal(capturedHeaders.get("x-goog-api-key"), "test-gemini-key");
    assert.deepEqual(capturedBody.generationConfig.responseModalities, ["AUDIO"]);
    assert.equal(capturedBody.generationConfig.speechConfig.voiceConfig.prebuiltVoiceConfig.voiceName, "Achird");
    assert.deepEqual(limiterCalls, ["auth-ip:203.0.113.10", "device:android-ci-device", "tts:203.0.113.10"]);
  } finally { globalThis.fetch = original; }
});

test("natural TTS rejects unsupported voice names and missing text", async () => {
  const invalidVoice = await gatewayFetch(new Request("https://jarvis.example/v1/tts", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ text: "hello", voice: "untrusted-voice" })
    }), env());
  assert.equal(invalidVoice.status, 400);
  const missingText = await gatewayFetch(new Request("https://jarvis.example/v1/tts", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ voice: "Aoede" })
    }), env());
  assert.equal(missingText.status, 400);
});

test("gateway chat rejects missing paired-device signatures", async () => {
  const res = await realWorkerFetch(request({ message: "unauthenticated request" }), env());
  assert.equal(res.status, 401);
  assert.match((await res.json()).error, /paired-device signature/i);
});

test("machine-readable patch mode bypasses Brain tool planning and requests JSON from Groq", async () => {
  const original = globalThis.fetch;
  let captured;
  globalThis.fetch = async (url, init) => {
    assert.equal(String(url), "https://api.groq.com/openai/v1/chat/completions");
    captured = JSON.parse(String(init?.body || "{}"));
    return response({ model: "groq-json-test", choices: [{ message: { content: JSON.stringify({
      summary: "Update the fixture",
      patch: "diff --git a/worker/src/answer.py b/worker/src/answer.py\\n--- a/worker/src/answer.py\\n+++ b/worker/src/answer.py\\n@@ -1 +1 @@\\n-answer = 1\\n+answer = 42\\n"
    }) } }] });
  };
  try {
    const body = JSON.stringify({
      message: "Improve this code by changing answer = 1 to answer = 42 and return the patch.",
      history: "Temporary repository fixture.",
      outputFormat: "jarvis_patch_v1",
    });
    const res = await gatewayFetch(new Request("https://jarvis.example/v1/chat", {
      method: "POST", headers: { "Content-Type": "application/json" }, body,
    }), env());
    const data = await res.json();
    assert.equal(res.status, 200);
    assert.equal(data.provider, "groq");
    assert.equal(data.reply.includes('"summary"'), true);
    assert.deepEqual(captured.response_format, { type: "json_object" });
    assert.match(captured.messages[0].content, /machine-readable autonomous patch proposal engine/i);
    assert.doesNotMatch(captured.messages[0].content, /plain, natural language/i);
  } finally { globalThis.fetch = original; }
});

test("all non-chat gateway capabilities reject anonymous requests", async () => {
  const routes = [
    ["/v1/web-agent", { url: "https://example.com", goal: "anonymous probe" }],
    ["/v1/tts", { text: "anonymous probe", voice: "Achird" }],
    ["/v1/food/calculate", { ingredients: [] }],
  ];
  for (const [path, body] of routes) {
    const res = await realWorkerFetch(new Request("https://jarvis.example" + path, {
      method: "POST",
      headers: { "Content-Type": "application/json", "CF-Connecting-IP": "203.0.113.10" },
      body: JSON.stringify(body),
    }), env());
    assert.equal(res.status, 401, path + " must require a paired-device signature");
  }
});

test("gateway signed requests reject replayed nonces and bind signatures to exact bodies", async () => {
  const body = JSON.stringify({ message: "replay test" });
  const timestamp = String(Date.now());
  const nonce = Buffer.from(crypto.getRandomValues(new Uint8Array(24))).toString("base64url");
  const path = "/v1/chat";
  const hash = Buffer.from(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(body))).toString("hex");
  const canonical = [timestamp, nonce, "POST", path, hash].join(".");
  const signature = Buffer.from(await crypto.subtle.sign(
    { name: "ECDSA", hash: "SHA-256" }, authKeys.privateKey, new TextEncoder().encode(canonical)
  )).toString("base64url");
  const headers = {
    "Content-Type": "application/json",
    "X-Jarvis-Device-Id": "android-ci-device",
    "X-Jarvis-Timestamp": timestamp,
    "X-Jarvis-Nonce": nonce,
    "X-Jarvis-Signature": signature,
  };
  const original = globalThis.fetch;
  globalThis.fetch = async () => response({ model: "gemini-test", status: "completed", steps: [{ type: "model_output", content: [{ type: "text", text: "Authenticated" }] }] });
  try {
    const first = await realWorkerFetch(new Request("https://jarvis.example" + path, { method: "POST", headers, body }), env());
    assert.equal(first.status, 200);
    const replay = await realWorkerFetch(new Request("https://jarvis.example" + path, { method: "POST", headers, body }), env());
    assert.equal(replay.status, 409);
    const changedBody = await realWorkerFetch(new Request("https://jarvis.example" + path, { method: "POST", headers, body: JSON.stringify({ message: "tampered" }) }), env());
    assert.equal(changedBody.status, 401);
  } finally { globalThis.fetch = original; }
});

test("versioned health endpoint is public and reports configured providers", async () => {
  const res = await gatewayFetch(new Request("https://jarvis.example/v1/health"), env());
  const data = await res.json();
  assert.equal(res.status, 200);
  assert.equal(data.ok, true);
  assert.equal(data.authenticationRequired, true);
  assert.equal(data.authentication, "paired_device_p256_signature");
});

test("paired-device chat sends helpful answer guidance and applies device rate limiting", async () => {
  const original = globalThis.fetch;
  let capturedBody;
  limiterCalls.length = 0;
  globalThis.fetch = async (_url, init) => {
    capturedBody = JSON.parse(String(init?.body || "{}"));
    return response({ model: "gemini-3.5-flash-lite", status: "completed", steps: [{ type: "model_output", content: [{ type: "text", text: "Tokenless chat works" }] }] });
  };
  try {
    const res = await gatewayFetch(request({ message: "hello", history: "YOU: previous question", specialistId: "knowledge" }), env());
    const data = await res.json();
    assert.equal(res.status, 200);
    assert.equal(data.reply, "Tokenless chat works");
    assert.match(capturedBody.system_instruction, /Answer the actual question first/);
    assert.match(capturedBody.system_instruction, /plain, natural language/);
    assert.ok(capturedBody.system_instruction.includes("\n"), "system prompt entries must be separated by real newlines");
    assert.ok(!capturedBody.system_instruction.includes("\\n"), "system prompt must not contain literal escaped newline sequences");
    assert.match(capturedBody.system_instruction, /ACTIVE SPECIALIST MODE \(knowledge\)/);
    assert.match(capturedBody.input, /previous question/);
    assert.match(capturedBody.input, /User message:\nhello/);
    assert.equal(capturedBody.generation_config.max_output_tokens, 3200);
    assert.equal(capturedBody.store, false, "Gemini Interactions must not persist stateless prompts or outputs");
    assert.deepEqual(limiterCalls, ["auth-ip:203.0.113.10", "device:android-ci-device"]);
  } finally { globalThis.fetch = original; }
});

test("technical debugging requests prefer the configured OpenAI Responses provider", async () => {
  const original = globalThis.fetch;
  let capturedUrl = "";
  let capturedHeaders;
  let capturedBody;
  globalThis.fetch = async (url, init) => {
    capturedUrl = String(url);
    capturedHeaders = new Headers(init?.headers);
    capturedBody = JSON.parse(String(init?.body || "{}"));
    return response({
      id: "resp_jarvis_test",
      model: "gpt-6.3-astra",
      status: "completed",
      output: [{
        id: "msg_jarvis_test",
        type: "message",
        role: "assistant",
        content: [{ type: "output_text", text: "I found the Kotlin defect and prepared a safe diagnosis." }]
      }]
    });
  };
  try {
    const res = await gatewayFetch(request({
      message: "Please debug this Kotlin coroutine and inspect the stack trace.",
      history: "Previous debugging context."
    }), env({ OPENAI_API_KEY: "test-openai-key", OPENAI_MODEL: "gpt-6.3-astra" }));
    const data = await res.json();
    assert.equal(res.status, 200);
    assert.equal(data.provider, "openai");
    assert.equal(data.model, "gpt-6.3-astra");
    assert.match(data.reply, /Kotlin defect/);
    assert.equal(capturedUrl, "https://api.openai.com/v1/responses");
    assert.equal(capturedHeaders.get("Authorization"), "Bearer test-openai-key");
    assert.equal(capturedBody.store, false);
    assert.equal(capturedBody.instructions.includes("Faizan"), true);
    assert.match(capturedBody.input, /Previous debugging context/);
    assert.match(capturedBody.input, /stack trace/);
  } finally { globalThis.fetch = original; }
});

test("OpenAI defaults to the lower-cost GPT-6.2 Sol model when no model override is configured", async () => {
  const original = globalThis.fetch;
  let capturedBody;
  globalThis.fetch = async (_url, init) => {
    capturedBody = JSON.parse(String(init?.body || "{}"));
    return response({
      id: "resp_openai_default_model_test",
      model: "gpt-6.2-sol",
      status: "completed",
      output: [{
        type: "message",
        role: "assistant",
        content: [{ type: "output_text", text: "Default model is configured." }]
      }]
    });
  };
  try {
    const res = await gatewayFetch(request({
      message: "Please debug this Android Kotlin stack trace."
    }), env({ OPENAI_API_KEY: "test-openai-key", OPENAI_MODEL: undefined }));
    const data = await res.json();
    assert.equal(res.status, 200);
    assert.equal(data.provider, "openai");
    assert.equal(capturedBody.model, "gpt-6.2-sol");
  } finally { globalThis.fetch = original; }
});

test("OpenAI provider health is visible only as configuration and never exposes its key", async () => {
  const res = await gatewayFetch(new Request("https://jarvis.example/v1/health"), env({
    OPENAI_API_KEY: "test-openai-key",
    OPENAI_MODEL: "gpt-6.3-astra"
  }));
  const data = await res.json();
  assert.equal(res.status, 200);
  assert.equal(data.providers.openai, true);
  assert.equal(JSON.stringify(data).includes("test-openai-key"), false);
  assert.ok(data.providerHealth.some(item => item.provider === "openai"));
});

test("chat is throttled by paired-device identity", async () => {
  const limitedEnv = env({ CHAT_LIMITER: { limit: async ({ key }) => ({ success: key === "device:android-ci-device" ? false : true }) } });
  const res = await gatewayFetch(request({ message: "hello" }), limitedEnv);
  assert.equal(res.status, 429);
});

test("web-agent endpoint rejects unsafe URL schemes before Browser Run", async () => {
  const res = await gatewayFetch(new Request("https://jarvis.example/v1/web-agent", {
    method: "POST",
    headers: { "Content-Type": "application/json", "CF-Connecting-IP": "203.0.113.10" },
    body: JSON.stringify({ url: "file:///etc/passwd", goal: "Read this" })
    }), env());
  assert.equal(res.status, 400);
  assert.match((await res.json()).error, /public HTTPS domain URLs/);
});

test("paired-device chat returns a provider response without a shared bearer token", async () => {
  const original = globalThis.fetch;
  globalThis.fetch = async () => response({ model: "gemini-3.5-flash-lite", status: "completed", steps: [{ type: "model_output", content: [{ type: "text", text: "Hello" }] }] });
  try {
    const res = await gatewayFetch(request({ message: "hello" }), env());
    const data = await res.json();
    assert.equal(res.status, 200);
    assert.equal(data.reply, "Hello");
    assert.equal(data.provider, "gemini");
  } finally { globalThis.fetch = original; }
});

test("specialist identity is validated and enforced in the trusted provider system prompt", async () => {
  const original = globalThis.fetch;
  let capturedBody = null;
  globalThis.fetch = async (_url, init) => {
    capturedBody = JSON.parse(String(init?.body || "{}"));
    return response({ model: "gemini-3.5-flash-lite", status: "completed", steps: [{ type: "model_output", content: [{ type: "text", text: "Food safety answer" }] }] });
  };
  try {
    const res = await gatewayFetch(request({ message: "Assess a HACCP hazard", specialistId: "food" }), env());
    const data = await res.json();
    assert.equal(res.status, 200);
    assert.equal(data.specialistId, "food");
    assert.match(capturedBody.system_instruction, /ACTIVE SPECIALIST MODE \(food\)/);
    assert.match(capturedBody.system_instruction, /food science and technology/i);
    const rejected = await gatewayFetch(request({ message: "hello", specialistId: "made-up" }), env());
    assert.equal(rejected.status, 400);
    assert.match((await rejected.json()).error, /Unknown JARVIS specialist/);
  } finally { globalThis.fetch = original; }
});

test("brain specialist orchestrates goals with evidence, routing, and safe execution boundaries", async () => {
  const original = globalThis.fetch;
  let capturedSystem = "";
  globalThis.fetch = async (_url, init) => {
    capturedSystem = JSON.parse(String(init?.body || "{}")).system_instruction || "";
    return response({ model: "gemini-brain-test", status: "completed", steps: [{ type: "model_output", content: [{ type: "text", text: "I will break this into verified steps." }] }] });
  };
  try {
    const res = await gatewayFetch(request({ message: "Plan a complex task", specialistId: "brain" }), env());
    const data = await res.json();
    assert.equal(res.status, 200);
    assert.equal(data.specialistId, "brain");
    assert.match(capturedSystem, /dependency-aware steps with clear completion criteria/i);
    assert.match(capturedSystem, /most relevant specialist/i);
    assert.match(capturedSystem, /correctness, safety, cost, latency, and reversibility/i);
    assert.match(capturedSystem, /Distinguish reasoning, proposed plans, tool availability, attempted actions, and verified outcomes/i);
    assert.match(capturedSystem, /never invent facts, tool calls, test results, or progress/i);
    assert.match(capturedSystem, /consequential actions approval-gated/i);
  } finally { globalThis.fetch = original; }
});

test("memory specialist enforces consent, minimization, provenance, and truthful memory controls", async () => {
  const original = globalThis.fetch;
  let capturedSystem = "";
  globalThis.fetch = async (_url, init) => {
    capturedSystem = JSON.parse(String(init?.body || "{}")).system_instruction || "";
    return response({ model: "gemini-memory-test", status: "completed", steps: [{ type: "model_output", content: [{ type: "text", text: "I can help review the memory item before saving it." }] }] });
  };
  try {
    const res = await gatewayFetch(request({ message: "Remember this preference", specialistId: "memory" }), env());
    const data = await res.json();
    assert.equal(res.status, 200);
    assert.equal(data.specialistId, "memory");
    assert.match(capturedSystem, /privacy-first personal memory librarian/i);
    assert.match(capturedSystem, /never silently convert a one-off disclosure into a durable profile fact/i);
    assert.match(capturedSystem, /passwords, API keys, authentication codes/i);
    assert.match(capturedSystem, /obtain explicit user consent/i);
    assert.match(capturedSystem, /offer a concise draft and state that nothing was saved/i);
    assert.match(capturedSystem, /source and time context/i);
    assert.match(capturedSystem, /never claim that information was saved, corrected, exported, or deleted without tool-confirmed evidence/i);
  } finally { globalThis.fetch = original; }
});

test("agent specialist defines bounded lifecycle, checkpoint recovery, cancellation, and approval rules", async () => {
  const original = globalThis.fetch;
  let capturedSystem = "";
  globalThis.fetch = async (_url, init) => {
    capturedSystem = JSON.parse(String(init?.body || "{}")).system_instruction || "";
    return response({ model: "gemini-agent-test", status: "completed", steps: [{ type: "model_output", content: [{ type: "text", text: "I will plan the task with checkpoints." }] }] });
  };
  try {
    const res = await gatewayFetch(request({ message: "Execute a multi-step task safely", specialistId: "agent" }), env());
    const data = await res.json();
    assert.equal(res.status, 200);
    assert.equal(data.specialistId, "agent");
    assert.match(capturedSystem, /explicit input, dependency, expected result, and verifiable completion condition/i);
    assert.match(capturedSystem, /waiting_for_approval/i);
    assert.match(capturedSystem, /resume from the last verified checkpoint/i);
    assert.match(capturedSystem, /never continue after cancellation/i);
    assert.match(capturedSystem, /fresh, specific user approval/i);
    assert.match(capturedSystem, /revalidate permissions and external state before continuing/i);
    assert.match(capturedSystem, /Never invent execution, persistence, recovery, or success/i);
    assert.match(capturedSystem, /planned, ready, running, waiting_for_approval, blocked, retryable_failure, cancelled, and completed/i);
    assert.match(capturedSystem, /idempotency/i);
    assert.match(capturedSystem, /retry limits and backoff/i);
    assert.match(capturedSystem, /deadlines/i);
  } finally { globalThis.fetch = original; }
});

test("all 21 specialist IDs have distinct non-empty server-owned instructions", async () => {
  const original = globalThis.fetch;
  const expected = ["command", "brain", "voice", "memory", "agent", "phone", "communication", "research", "knowledge", "finance", "health", "fitness", "food", "education", "scholarships", "library", "productivity", "security", "developer", "tools", "improvement"];
  let capturedSystem = "";
  const specialistInstructions = new Set();
  globalThis.fetch = async (_url, init) => {
    capturedSystem = JSON.parse(String(init?.body || "{}")).system_instruction || "";
    return response({ model: "gemini-test", status: "completed", steps: [{ type: "model_output", content: [{ type: "text", text: "Specialist response" }] }] });
  };
  try {
    for (const specialistId of expected) {
      const res = await gatewayFetch(request({ message: "Run a specialist task", specialistId }), env());
      const data = await res.json();
      assert.equal(res.status, 200, "specialist rejected: " + specialistId);
      assert.equal(data.specialistId, specialistId);
      if (specialistId === "command") {
        assert.match(capturedSystem, /truthful Command Centre/i);
        assert.match(capturedSystem, /source and observation time/i);
        assert.match(capturedSystem, /current, stale, unavailable, or failed/i);
        assert.match(capturedSystem, /configured from reachable/i);
        assert.match(capturedSystem, /missing telemetry as unknown rather than healthy/i);
        assert.match(capturedSystem, /claim an action succeeded without its result/i);
      }
      assert.match(capturedSystem, new RegExp("ACTIVE SPECIALIST MODE \\(" + specialistId + "\\)"));
      const marker = "ACTIVE SPECIALIST MODE (" + specialistId + "): ";
      const instruction = capturedSystem.split(marker)[1]?.split(" You are connected to an Android app.")[0]?.trim();
      assert.ok(instruction && instruction.length > 80, "missing specialist instruction: " + specialistId);
      specialistInstructions.add(instruction);
    }
    assert.equal(specialistInstructions.size, 21, "each section must have a distinct specialist instruction");
  } finally { globalThis.fetch = original; }
});

test("standard GEMINI_API_KEY secret name is accepted as a Gemini alias", async () => {
  const original = globalThis.fetch;
  let calledKey = "";
  globalThis.fetch = async (_url, init) => {
    calledKey = new Headers(init?.headers).get("x-goog-api-key") || "";
    return response({ model: "gemini-3.5-flash-lite", status: "completed", steps: [{ type: "model_output", content: [{ type: "text", text: "Alias works" }] }] });
  };
  try {
    const onlyGemini = env({
      JARVIS_AI_KEY: undefined,
      GEMINI_API_KEY: "standard-gemini-secret",

      GROQ_API_KEY: undefined,
      AI: undefined
    });
    const health = await gatewayFetch(new Request("https://jarvis.example/health"), onlyGemini);
    assert.equal((await health.json()).providers.gemini, true);
    const res = await gatewayFetch(request({ message: "hello" }), onlyGemini);
    const data = await res.json();
    assert.equal(res.status, 200);
    assert.equal(data.provider, "gemini");
    assert.equal(data.reply, "Alias works");
    assert.equal(calledKey, "standard-gemini-secret");
  } finally { globalThis.fetch = original; }
});

test("Gemini-only configuration works without a broker key", async () => {
  const original = globalThis.fetch;
  let calledUrl = "";
  let calledHeaders;
  globalThis.fetch = async (url, init) => {
    calledUrl = String(url);
    calledHeaders = new Headers(init?.headers);
    return response({ model: "gemini-3.5-flash-lite", status: "completed", steps: [{ type: "model_output", content: [{ type: "text", text: "Gemini only" }] }] });
  };
  try {
    const res = await gatewayFetch(
      request({ message: "hello" }),
      env({ JARVIS_AI_KEY: "  \"test-gemini-\r\nkey\"  " }));
    const data = await res.json();
    assert.equal(res.status, 200);
    assert.equal(data.reply, "Gemini only");
    assert.equal(data.provider, "gemini");
    assert.equal(calledUrl, "https://generativelanguage.googleapis.com/v1beta/interactions");
    assert.equal(calledHeaders.get("x-goog-api-key"), "test-gemini-key");
  } finally { globalThis.fetch = original; }
});

test("Groq provider is called through its OpenAI-compatible chat endpoint", async () => {
  const original = globalThis.fetch;
  let calledUrl = "";
  globalThis.fetch = async (url) => {
    calledUrl = String(url);
    return response({ model: "openai/gpt-oss-20b", choices: [{ message: { content: "Groq reply" } }] });
  };
  try {
    const res = await gatewayFetch(request({ message: "debug this code" }), env({ JARVIS_AI_KEY: undefined
    }));
    const data = await res.json();
    assert.equal(res.status, 200);
    assert.equal(data.provider, "groq");
    assert.equal(data.reply, "Groq reply");
    assert.equal(calledUrl, "https://api.groq.com/openai/v1/chat/completions");
  } finally { globalThis.fetch = original; }
});

test("Grok Responses API is used as a final provider fallback when configured", async () => {
  const original = globalThis.fetch;
  const calls = [];
  globalThis.fetch = async (url, init) => {
    calls.push({ url: String(url), headers: new Headers(init?.headers), body: JSON.parse(String(init?.body || "{}")) });
    if (String(url).includes("generativelanguage.googleapis.com")) return response({ error: "Gemini unavailable" }, 503);
    if (String(url).includes("api.groq.com")) return response({ error: "Groq unavailable" }, 503);
    return response({ id: "resp_test", model: "grok-4.7", status: "completed", output: [
      { type: "message", role: "assistant", content: [{ type: "output_text", text: "Grok fallback reply" }] }
    ] });
  };
  try {
    const res = await gatewayFetch(request({ message: "hello" }), env({
      GROK_API_KEY: "test-grok-secret",
      GROK_ENABLED: "true",
      GROQ_API_KEY: undefined,
      AI: undefined
    }));
    const data = await res.json();
    assert.equal(res.status, 200);
    assert.equal(data.provider, "grok");
    assert.equal(data.reply, "Grok fallback reply");
    const grokCall = calls.at(-1);
    assert.equal(grokCall.url, "https://api.x.ai/v1/responses");
    assert.equal(grokCall.headers.get("Authorization"), "Bearer test-grok-secret");
    assert.equal(grokCall.body.model, "grok-4.7");
    assert.equal(grokCall.body.store, false, "Grok Responses must not persist stateless prompts or outputs");
    assert.equal(grokCall.body.input[0].role, "system");
    assert.equal(JSON.stringify(data).includes("test-grok-secret"), false);
  } finally { globalThis.fetch = original; }
});

test("health reports Grok configuration without exposing its key", async () => {
  const secret = "private-grok-secret";
  const res = await gatewayFetch(new Request("https://jarvis.example/health"), env({ GROK_API_KEY: secret, GROK_ENABLED: "true" }));
  const data = await res.json();
  assert.equal(data.providers.grok, true);
  assert.equal(JSON.stringify(data).includes(secret), false);
});

test("potentially billable Grok and Workers AI fallbacks remain disabled without explicit opt-in", async () => {
  const original = globalThis.fetch;
  let providerCalls = 0;
  let aiCalls = 0;
  globalThis.fetch = async () => {
    providerCalls++;
    throw new Error("No direct provider should be called");
  };
  try {
    const res = await gatewayFetch(request({ message: "hello" }), env({
      JARVIS_AI_KEY: undefined,
      GROQ_API_KEY: undefined,
      GROK_API_KEY: "configured-but-disabled",
      GROK_ENABLED: "false",
      WORKERS_AI_ENABLED: "false",
      AI: { run: async () => { aiCalls++; return { response: "should not run" }; } }
    }));
    const data = await res.json();
    assert.equal(res.status, 503);
    assert.match(data.error, /No AI provider is configured/);
    assert.equal(providerCalls, 0);
    assert.equal(aiCalls, 0);
  } finally { globalThis.fetch = original; }
});

test("Cloudflare Workers AI is available as a provider fallback", async () => {
  const res = await gatewayFetch(request({ message: "hello" }), env({
    JARVIS_AI_KEY: undefined, GROQ_API_KEY: undefined, 
    AI: { run: async () => ({ response: "Cloudflare reply" }) }
    }));
  const data = await res.json();
  assert.equal(res.status, 200);
  assert.equal(data.provider, "workers_ai");
  assert.equal(data.reply, "Cloudflare reply");
  assert.equal(data.model, "@cf/zai-org/glm-4.7-flash");
});

test("Workers AI receives the live request AbortSignal and stops before a later provider fallback", async () => {
  const originalFetch = globalThis.fetch;
  const controller = new AbortController();
  let providerSignal = null;
  let markStarted;
  const started = new Promise((resolve) => { markStarted = resolve; });
  const laterProviderCalls = [];
  globalThis.fetch = async (url) => {
    laterProviderCalls.push(String(url));
    throw new Error("A later provider must not start after client cancellation");
  };
  const req = new Request("https://jarvis.example/v1/chat", {
    method: "POST",
    headers: { "Content-Type": "application/json", "CF-Connecting-IP": "203.0.113.10" },
    body: JSON.stringify({ message: "hello" }),
    signal: controller.signal,
  });
  try {
    const pending = gatewayFetch(req, env({
      JARVIS_AI_KEY: undefined,
      GEMINI_API_KEY: undefined,
      GROQ_API_KEY: undefined,
      GROK_API_KEY: "test-grok-secret",
      GROK_ENABLED: "true",
      WORKERS_AI_ENABLED: "true",
      AI: {
        run: async (_model, _inputs, options) => {
          providerSignal = options?.signal;
          markStarted();
          return new Promise((_resolve, reject) => {
            const abort = () => {
              const error = new Error("Workers AI observed request cancellation");
              error.name = "AbortError";
              reject(error);
            };
            if (providerSignal?.aborted) abort();
            else providerSignal?.addEventListener("abort", abort, { once: true });
          });
        },
      },
    }));
    await started;
    assert.ok(providerSignal instanceof AbortSignal, "the binding must receive an AbortSignal in AiOptions");
    assert.equal(providerSignal.aborted, false);

    controller.abort();

    await assert.rejects(pending, (error) =>
      error?.name === "AbortError" || /cancelled/i.test(String(error?.message || "")));
    assert.equal(providerSignal.aborted, true, "the exact Workers AI signal must observe client disconnect");
    assert.equal(laterProviderCalls.length, 0, "a cancelled AI run must not start the later Grok provider");
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("actual oversized request bodies are rejected", async () => {
  const res = await gatewayFetch(request({ message: "x".repeat(24_100) }), env());
  assert.equal(res.status, 413);
});

test("chat fails clearly when no provider is configured", async () => {
  const res = await gatewayFetch(request({ message: "hello" }), env({
    JARVIS_AI_KEY: undefined,  GROQ_API_KEY: undefined, AI: undefined
    }));
  assert.equal(res.status, 503);
});

test("preflight allows the Authorization header", async () => {
  const res = await gatewayFetch(new Request("https://jarvis.example/v1/chat", { method: "OPTIONS" }), env());
  assert.equal(res.status, 204);
  assert.equal(res.headers.get("Access-Control-Allow-Headers"), "Content-Type, Authorization, X-Jarvis-Device-Id, X-Jarvis-Timestamp, X-Jarvis-Nonce, X-Jarvis-Signature");
});

test("Cloudflare rate-limit binding receives the documented key object", async () => {
  let received;
  const res = await gatewayFetch(
    request({ message: "hello" }),
    env({ CHAT_LIMITER: { limit: async (options) => { received = options; return { success: false }; } } }));
  assert.deepEqual(received, { key: "auth-ip:203.0.113.10" });
  assert.equal(res.status, 429);
});

test("health reports Cloudflare Browser Run binding without exposing credentials", async () => {
  const res = await gatewayFetch(new Request("https://jarvis.example/health"), env({ BROWSER: {} }));
  const data = await res.json();
  assert.equal(res.status, 200);
  assert.equal(data.providers.cloudflare_browser, true);
});

test("web-agent rejects literal public IPs before launching a browser", async () => {
  const res = await gatewayFetch(
    new Request("https://jarvis.example/v1/web-agent", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url: "https://8.8.8.8/", goal: "Read this page." })
    }),
    env({ BROWSER: {} }));
  assert.equal(res.status, 400);
});

test("web-agent rejects non-HTTPS, private and wildcard-DNS targets before launching Browser Run", async () => {
  for (const target of [
    "http://example.com/",
    "https://127.0.0.1/",
    "https://169.254.169.254/",
    "https://2130706433/",
    "https://127.0.0.1.nip.io/",
    "https://169.254.169.254.sslip.io/",
    "https://db.internal/",
    "https://user:pass@example.com/",
  ]) {
    const res = await gatewayFetch(
      new Request("https://jarvis.example/v1/web-agent", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ url: target, goal: "Read this page." })
      }),
      env({ BROWSER: {} }));
    assert.equal(res.status, 400, target);
  }
});

test("web-agent reports missing Cloudflare Browser configuration clearly", async () => {
  const res = await gatewayFetch(
    new Request("https://jarvis.example/v1/web-agent", {
      method: "POST",
      headers: { "Content-Type": "application/json",  },
      body: JSON.stringify({ url: "https://example.com/", goal: "Read this page." })
    }),
    env({ BROWSER: undefined }));
  assert.equal(res.status, 503);
  assert.match((await res.json()).error, /Cloudflare Browser Run binding/);
});

test("web-agent fails closed before Browser Run when public-IP egress is not independently qualified", async () => {
  let browserLaunchCalls = 0;
  const res = await gatewayFetch(new Request("https://jarvis.example/v1/web-agent", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ url: "https://public.example.org/article", goal: "Read this page." }),
  }), env({
    BROWSER: {
      fetch: async () => {
        browserLaunchCalls++;
        return new Response("unexpected Browser Run launch");
      },
    },
    BROWSER_PUBLIC_EGRESS_ISOLATION_QUALIFIED: "false",
  }));
  assert.equal(res.status, 503);
  assert.match((await res.json()).error, /network-layer public-IP egress boundary/i);
  assert.equal(browserLaunchCalls, 0, "unqualified arbitrary page requests must not start a browser session");
});

test("client disconnect aborts the active provider request and prevents billable fallback", async () => {
  const originalFetch = globalThis.fetch;
  const controller = new AbortController();
  const providerCalls = [];
  let upstreamSignal = null;
  let markStarted;
  const started = new Promise((resolve) => { markStarted = resolve; });
  globalThis.fetch = async (url, init) => {
    providerCalls.push(String(url));
    upstreamSignal = init.signal;
    markStarted();
    return new Promise((_resolve, reject) => {
      const abort = () => {
        const error = new Error("upstream fetch observed client cancellation");
        error.name = "AbortError";
        reject(error);
      };
      if (init.signal.aborted) abort();
      else init.signal.addEventListener("abort", abort, { once: true });
    });
  };

  try {
    const requestController = controller;
    const req = new Request("https://jarvis.example/v1/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json", "CF-Connecting-IP": "203.0.113.10" },
      body: JSON.stringify({ message: "Hello JARVIS, explain the project state." }),
      signal: requestController.signal,
    });
    const pending = gatewayFetch(req, env());
    await started;
    assert.equal(providerCalls.length, 1, "only the first provider should be active");
    assert.equal(upstreamSignal.aborted, false);

    controller.abort();

    await assert.rejects(pending, (error) =>
      error?.name === "AbortError" || /cancelled/i.test(String(error?.message || "")));
    assert.equal(upstreamSignal.aborted, true, "the provider HTTP request must receive cancellation");
    assert.equal(providerCalls.length, 1, "cancellation must not start another provider");
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("provider timeout remains active while reading the response body and allows fallback", async () => {
  const originalFetch = globalThis.fetch;
  const originalSetTimeout = globalThis.setTimeout;
  const providerCalls = [];
  globalThis.setTimeout = (callback, delay, ...args) =>
    originalSetTimeout(callback, delay === 25_000 ? 5 : delay, ...args);
  globalThis.fetch = async (url, init) => {
    const target = String(url);
    providerCalls.push(target);
    if (target.includes("generativelanguage.googleapis.com")) {
      return new Response(new ReadableStream({
        start(controller) {
          init.signal.addEventListener("abort", () => controller.error(new Error("simulated stalled response body")), { once: true });
        }
    }), { status: 200, headers: { "Content-Type": "application/json" } });
    }
    if (target.includes("api.groq.com")) {
      return response({ model: "groq-timeout-fallback", choices: [{ message: { content: "Fallback completed after the first provider stalled." } }] });
    }
    throw new Error("Unexpected provider request: " + target);
  };
  try {
    const res = await gatewayFetch(request({ message: "Give me a helpful answer about this question." }), env());
    const data = await res.json();
    assert.equal(res.status, 200);
    assert.equal(data.provider, "groq");
    assert.equal(data.reply, "Fallback completed after the first provider stalled.");
    assert.equal(providerCalls.length, 2);
  } finally {
    globalThis.fetch = originalFetch;
    globalThis.setTimeout = originalSetTimeout;
  }
});

test("complex requests use two independent providers and a distinct council chair", async () => {
  const original = globalThis.fetch;
  const providerCalls = [];
  let chairInput = null;
  globalThis.fetch = async (url, init) => {
    const target = String(url);
    providerCalls.push(target);
    if (target.includes("generativelanguage.googleapis.com")) {
      return response({ model: "gemini-council-test", status: "completed", steps: [
        { type: "model_output", content: [{ type: "text", text: "Gemini independent analysis." }] }
      ] });
    }
    if (target.includes("api.groq.com")) {
      return response({ model: "groq-council-test", choices: [{ message: { content: "Groq independent analysis." } }] });
    }
    throw new Error("Unexpected provider request: " + target);
  };
  try {
    const councilEnv = env({
      AI: { run: async (_model, input) => {
        chairInput = input;
        return { response: "Council reviewed both analyses and produced a balanced recommendation." };
      } }
    });
    const res = await gatewayFetch(request({
      message: "Compare and design a robust approach for a community scholarship search, including trade-offs, risks, and a practical implementation plan."
    }), councilEnv);
    const data = await res.json();
    assert.equal(res.status, 200);
    assert.equal(data.strategy, "llm-council");
    assert.equal(data.reply, "Council reviewed both analyses and produced a balanced recommendation.");
    assert.deepEqual(data.council, { used: true, peers: ["gemini", "groq"], chair: "workers_ai" });
    assert.equal(providerCalls.length, 2);
    assert.match(chairInput.messages[0].content, /COUNCIL ROLE: You are the final JARVIS Council Chair/);
    assert.match(chairInput.messages[1].content, /Gemini independent analysis/);
    assert.match(chairInput.messages[1].content, /Groq independent analysis/);
  } finally { globalThis.fetch = original; }
});

test("complex requests fall back to one model when fewer than three providers are configured", async () => {
  const original = globalThis.fetch;
  let calls = 0;
  globalThis.fetch = async () => {
    calls++;
    return response({ model: "gemini-single-test", status: "completed", steps: [
      { type: "model_output", content: [{ type: "text", text: "Single-provider fallback answer." }] }
    ] });
  };
  try {
    const onlyGemini = env({

      GROQ_API_KEY: undefined,
      AI: undefined,
      GROK_API_KEY: undefined
    });
    const res = await gatewayFetch(request({
      message: "Evaluate the risks and compare implementation alternatives for a durable task recovery architecture."
    }), onlyGemini);
    const data = await res.json();
    assert.equal(res.status, 200);
    assert.equal(data.reply, "Single-provider fallback answer.");
    assert.deepEqual(data.council, { used: false });
    assert.equal(calls, 1);
  } finally { globalThis.fetch = original; }
});
