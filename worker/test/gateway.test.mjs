import test from "node:test";
import assert from "node:assert/strict";
import worker, { summarizeWebPageWithProviders } from "../src/index.ts";

const token = "a".repeat(64);
const limiterCalls = [];
const limiter = { limit: async ({ key }) => { limiterCalls.push(key); return { success: true }; } };
const createHealthDb = () => {
  const rows = new Map();
  return {
    prepare(sql) {
      let values = [];
      const statement = {
        bind(...args) { values = args; return statement; },
        async first() {
          if (!sql.startsWith("SELECT")) return null;
          if (sql.includes("LIMIT 1")) return rows.size ? { provider: rows.keys().next().value } : null;
          return rows.get(values[0]) || null;
        },
        async run() {
          if (sql.startsWith("INSERT")) rows.set(values[0], {
            config_fingerprint: values[1], status: values[2], failure_count: values[3],
            cooldown_until_ms: values[4], last_error_class: values[5],
            last_latency_ms: values[6], last_success_at_ms: values[7],
          });
          return {};
        },
      };
      return statement;
    },
  };
};
const env = (extra = {}) => ({
  JARVIS_APP_TOKEN: token,
  JARVIS_AI_KEY: "test-gemini-key",
  OPENROUTER_API_KEY: "test-openrouter-key",
  GROQ_API_KEY: "test-groq-key",
  AI: { run: async () => ({ response: "Workers AI test" }) },
  WORKERS_AI_ENABLED: "true",
  DEVICE_DB: createHealthDb(),
  CHAT_LIMITER: limiter,
  ...extra,
});
const request = (body, bearer = null) => new Request("https://jarvis.example/v1/chat", {
  method: "POST",
  headers: { "Content-Type": "application/json", ...(bearer ? { Authorization: `Bearer ${bearer}` } : {}), "CF-Connecting-IP": "203.0.113.10" },
  body: JSON.stringify(body),
});
const response = (data, status = 200) => new Response(JSON.stringify(data), { status });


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
    const res = await worker.fetch(new Request("https://jarvis.example/v1/tts", {
      method: "POST",
      headers: { "Content-Type": "application/json", "CF-Connecting-IP": "203.0.113.10" },
      body: JSON.stringify({ text: "Hello, I'm JARVIS.", voice: "Achird" }),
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
    assert.deepEqual(limiterCalls, ["tts:203.0.113.10"]);
  } finally { globalThis.fetch = original; }
});

test("natural TTS rejects unsupported voice names and missing text", async () => {
  const invalidVoice = await worker.fetch(new Request("https://jarvis.example/v1/tts", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ text: "hello", voice: "untrusted-voice" }),
  }), env());
  assert.equal(invalidVoice.status, 400);
  const missingText = await worker.fetch(new Request("https://jarvis.example/v1/tts", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ voice: "Aoede" }),
  }), env());
  assert.equal(missingText.status, 400);
});

test("health exposes configuration flags but no secrets", async () => {
  const res = await worker.fetch(new Request("https://jarvis.example/health"), env());
  const data = await res.json();
  assert.equal(res.status, 200);
  assert.equal(data.authenticationConfigured, true);
  assert.equal(JSON.stringify(data).includes(token), false);
});

test("health exposes only a short one-way app-token fingerprint", async () => {
  const res = await worker.fetch(new Request("https://jarvis.example/health"), env());
  const data = await res.json();
  assert.match(data.appTokenFingerprint, /^[a-f0-9]{16}$/);
  assert.equal(JSON.stringify(data).includes(token), false);
});

test("versioned health endpoint is public and reports tokenless access", async () => {
  const res = await worker.fetch(new Request("https://jarvis.example/v1/health"), env());
  const data = await res.json();
  assert.equal(res.status, 200);
  assert.equal(data.ok, true);
  assert.equal(data.publicAccess, true);
  assert.equal(JSON.stringify(data).includes(token), false);
});

test("chat succeeds without Authorization, sends helpful answer guidance, and applies IP rate limiting", async () => {
  const original = globalThis.fetch;
  let capturedBody;
  limiterCalls.length = 0;
  globalThis.fetch = async (_url, init) => {
    capturedBody = JSON.parse(String(init?.body || "{}"));
    return response({ model: "gemini-3.1-flash-lite", status: "completed", steps: [{ type: "model_output", content: [{ type: "text", text: "Tokenless chat works" }] }] });
  };
  try {
    const res = await worker.fetch(request({ message: "hello", history: "YOU: previous question", specialistId: "knowledge" }), env());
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
    assert.deepEqual(limiterCalls, ["ip:203.0.113.10"]);
  } finally { globalThis.fetch = original; }
});

test("chat is throttled by the edge-observed client IP", async () => {
  const limitedEnv = env({ CHAT_LIMITER: { limit: async ({ key }) => ({ success: key === "ip:203.0.113.10" ? false : true }) } });
  const res = await worker.fetch(request({ message: "hello" }), limitedEnv);
  assert.equal(res.status, 429);
});

test("browser summarization honors provider health gates and falls back without retrying disabled providers", async () => {
  const original = globalThis.fetch;
  const calls = [];
  globalThis.fetch = async (url) => {
    const target = String(url);
    calls.push(target);
    if (target.includes("generativelanguage.googleapis.com")) {
      return response({ error: { message: "invalid API key" } }, 401);
    }
    if (target.includes("api.groq.com")) {
      return response({ model: "groq-test", choices: [{ message: { content: "Groq summary" } }] });
    }
    throw new Error("Unexpected provider request: " + target);
  };
  try {
    const testEnv = env({ JARVIS_AI_KEY: "browser-invalid-gemini-key", GROQ_API_KEY: "browser-groq-key" });
    const first = await summarizeWebPageWithProviders(
      testEnv, "Summarize this page", "Read-only research", "Page content", "Raw page text",
    );
    assert.deepEqual(first, { answer: "Groq summary", model: "groq-test", provider: "groq" });
    assert.equal(calls.filter((url) => url.includes("generativelanguage.googleapis.com")).length, 1);
    assert.equal(calls.filter((url) => url.includes("api.groq.com")).length, 1);

    const second = await summarizeWebPageWithProviders(
      testEnv, "Summarize this page", "Read-only research", "Page content", "Raw page text",
    );
    assert.deepEqual(second, { answer: "Groq summary", model: "groq-test", provider: "groq" });
    assert.equal(calls.filter((url) => url.includes("generativelanguage.googleapis.com")).length, 1,
      "the disabled Gemini provider must be skipped after its authentication failure");
    assert.equal(calls.filter((url) => url.includes("api.groq.com")).length, 2);
  } finally { globalThis.fetch = original; }
});

test("browser research endpoint accepts no user-managed gateway token", async () => {
  const res = await worker.fetch(new Request("https://jarvis.example/v1/web-agent", {
    method: "POST",
    headers: { "Content-Type": "application/json", "CF-Connecting-IP": "203.0.113.10" },
    body: JSON.stringify({ url: "file:///etc/passwd", goal: "Read this" }),
  }), env());
  assert.equal(res.status, 400);
  assert.match((await res.json()).error, /public HTTP or HTTPS/);
});

test("tokenless chat returns a provider response without requiring Authorization", async () => {
  const original = globalThis.fetch;
  globalThis.fetch = async () => response({ model: "gemini-3.1-flash-lite", status: "completed", steps: [{ type: "model_output", content: [{ type: "text", text: "Hello" }] }] });
  try {
    const res = await worker.fetch(request({ message: "hello" }), env());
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
    return response({ model: "gemini-3.1-flash-lite", status: "completed", steps: [{ type: "model_output", content: [{ type: "text", text: "Food safety answer" }] }] });
  };
  try {
    const res = await worker.fetch(request({ message: "Assess a HACCP hazard", specialistId: "food" }), env());
    const data = await res.json();
    assert.equal(res.status, 200);
    assert.equal(data.specialistId, "food");
    assert.match(capturedBody.system_instruction, /ACTIVE SPECIALIST MODE \(food\)/);
    assert.match(capturedBody.system_instruction, /food science and technology/i);
    const rejected = await worker.fetch(request({ message: "hello", specialistId: "made-up" }), env());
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
    const res = await worker.fetch(request({ message: "Plan a complex task", specialistId: "brain" }), env());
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
    const res = await worker.fetch(request({ message: "Remember this preference", specialistId: "memory" }), env());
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
    const res = await worker.fetch(request({ message: "Execute a multi-step task safely", specialistId: "agent" }), env());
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
      const res = await worker.fetch(request({ message: "Run a specialist task", specialistId }), env());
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
    return response({ model: "gemini-3.1-flash-lite", status: "completed", steps: [{ type: "model_output", content: [{ type: "text", text: "Alias works" }] }] });
  };
  try {
    const onlyGemini = env({
      JARVIS_AI_KEY: undefined,
      GEMINI_API_KEY: "standard-gemini-secret",
      OPENROUTER_API_KEY: undefined,
      GROQ_API_KEY: undefined,
      AI: undefined,
    });
    const health = await worker.fetch(new Request("https://jarvis.example/health"), onlyGemini);
    assert.equal((await health.json()).providers.gemini, true);
    const res = await worker.fetch(request({ message: "hello" }), onlyGemini);
    const data = await res.json();
    assert.equal(res.status, 200);
    assert.equal(data.provider, "gemini");
    assert.equal(data.reply, "Alias works");
    assert.equal(calledKey, "standard-gemini-secret");
  } finally { globalThis.fetch = original; }
});

test("replacement _2 provider secrets are used when primary secret names are absent", async () => {
  const original = globalThis.fetch;
  const cases = [
    { provider: "gemini", alias: "GEMINI_API_KEY_2", url: "generativelanguage.googleapis.com", reply: { model: "gemini-test", status: "completed", steps: [{ type: "model_output", content: [{ type: "text", text: "Gemini alias 2" }] }] }, header: "x-goog-api-key" },
    { provider: "groq", alias: "GROQ_API_KEY_2", url: "api.groq.com", reply: { model: "groq-test", choices: [{ message: { content: "Groq alias 2" } }] }, header: "authorization" },
    { provider: "openrouter", alias: "OPENROUTER_API_KEY_2", url: "openrouter.ai", reply: { model: "openrouter-test", choices: [{ message: { content: "OpenRouter alias 2" } }] }, header: "authorization" },
    { provider: "grok", alias: "GROK_API_KEY_2", url: "api.x.ai", reply: { model: "grok-test", output_text: "Grok alias 2" }, header: "authorization" },
  ];
  try {
    for (const item of cases) {
      let capturedHeader = "";
      globalThis.fetch = async (url, init) => {
        assert.match(String(url), new RegExp(item.url));
        capturedHeader = new Headers(init?.headers).get(item.header) || "";
        return response(item.reply);
      };
      const secrets = {
        JARVIS_AI_KEY: undefined, GEMINI_API_KEY: undefined, GEMINI_API_KEY_2: undefined,
        OPENROUTER_API_KEY: undefined, OPENROUTER_API_KEY_2: undefined,
        GROQ_API_KEY: undefined, GROQ_API_KEY_2: undefined,
        GROK_API_KEY: undefined, GROK_API_KEY_2: undefined,
        AI: undefined,
      };
      secrets[item.alias] = "replacement-secret-for-test";
      const res = await worker.fetch(request({ message: "hello" }), env(secrets));
      const data = await res.json();
      assert.equal(res.status, 200, item.provider + " should accept its replacement secret");
      assert.equal(data.provider, item.provider);
      assert.equal(capturedHeader, item.header === "authorization"
        ? "Bearer replacement-secret-for-test" : "replacement-secret-for-test");
    }
  } finally { globalThis.fetch = original; }
});

test("Gemini-only configuration works without an OpenRouter key", async () => {
  const original = globalThis.fetch;
  let calledUrl = "";
  let calledHeaders;
  globalThis.fetch = async (url, init) => {
    calledUrl = String(url);
    calledHeaders = new Headers(init?.headers);
    return response({ model: "gemini-3.1-flash-lite", status: "completed", steps: [{ type: "model_output", content: [{ type: "text", text: "Gemini only" }] }] });
  };
  try {
    const res = await worker.fetch(
      request({ message: "hello" }),
      env({ OPENROUTER_API_KEY: undefined, JARVIS_AI_KEY: "  \"test-gemini-\r\nkey\"  " }),
    );
    const data = await res.json();
    assert.equal(res.status, 200);
    assert.equal(data.reply, "Gemini only");
    assert.equal(data.provider, "gemini");
    assert.equal(calledUrl, "https://generativelanguage.googleapis.com/v1beta/interactions");
    assert.equal(calledHeaders.get("x-goog-api-key"), "test-gemini-key");
  } finally { globalThis.fetch = original; }
});

test("OpenRouter is tried when Gemini fails", async () => {
  const original = globalThis.fetch;
  let calls = 0;
  globalThis.fetch = async () => ++calls === 1
    ? response({ error: "temporary" }, 503)
    : response({ model: "free-test", choices: [{ message: { content: "Fallback" } }] });
  try {
    const res = await worker.fetch(request({ message: "hello" }), env({ GROQ_API_KEY: undefined, AI: undefined }));
    const data = await res.json();
    assert.equal(res.status, 200);
    assert.equal(data.reply, "Fallback");
    assert.equal(data.provider, "openrouter");
    assert.equal(calls, 2);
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
    const res = await worker.fetch(request({ message: "debug this code" }), env({ JARVIS_AI_KEY: undefined, OPENROUTER_API_KEY: undefined }));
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
    if (String(url).includes("openrouter.ai")) return response({ error: "OpenRouter unavailable" }, 503);
    return response({ id: "resp_test", model: "grok-4.7", status: "completed", output: [
      { type: "message", role: "assistant", content: [{ type: "output_text", text: "Grok fallback reply" }] }
    ] });
  };
  try {
    const res = await worker.fetch(request({ message: "hello" }), env({
      GROK_API_KEY: "test-grok-secret",
      GROQ_API_KEY: undefined,
      OPENROUTER_API_KEY: "test-openrouter-key",
      AI: undefined,
    }));
    const data = await res.json();
    assert.equal(res.status, 200);
    assert.equal(data.provider, "grok");
    assert.equal(data.reply, "Grok fallback reply");
    const grokCall = calls.at(-1);
    assert.equal(grokCall.url, "https://api.x.ai/v1/responses");
    assert.equal(grokCall.headers.get("Authorization"), "Bearer test-grok-secret");
    assert.equal(grokCall.body.model, "grok-4.7");
    assert.equal(grokCall.body.input[0].role, "system");
    assert.equal(JSON.stringify(data).includes("test-grok-secret"), false);
  } finally { globalThis.fetch = original; }
});

test("health reports Grok configuration without exposing its key", async () => {
  const secret = "private-grok-secret";
  const res = await worker.fetch(new Request("https://jarvis.example/health"), env({ GROK_API_KEY: secret }));
  const data = await res.json();
  assert.equal(data.providers.grok, true);
  assert.equal(JSON.stringify(data).includes(secret), false);
});

test("opted-in Cloudflare Workers AI uses the current Free-plan-compatible model as fallback", async () => {
  let selectedModel = "";
  const res = await worker.fetch(request({ message: "hello" }), env({
    JARVIS_AI_KEY: undefined, GROQ_API_KEY: undefined, OPENROUTER_API_KEY: undefined,
    // Simulate the stale dashboard override seen in the failed live run.
    WORKERS_AI_MODEL: "@cf/meta/infire-llama-3.1-8b-instruct",
    AI: { run: async (model) => {
      selectedModel = model;
      return { response: "Cloudflare reply" };
    } },
  }));
  const data = await res.json();
  assert.equal(res.status, 200);
  assert.equal(data.provider, "workers_ai");
  assert.equal(data.reply, "Cloudflare reply");
  assert.equal(selectedModel, "@cf/zai-org/glm-4.7-flash");
});

test("GLM Workers AI OpenAI-compatible choices response is parsed into chat text", async () => {
  const res = await worker.fetch(request({ message: "hello" }), env({
    JARVIS_AI_KEY: undefined, GROQ_API_KEY: undefined, OPENROUTER_API_KEY: undefined,
    AI: { run: async () => ({
      model: "@cf/zai-org/glm-4.7-flash",
      choices: [{ message: { role: "assistant", content: "GLM compatible reply" }, finish_reason: "stop" }],
    }) },
  }));
  const data = await res.json();
  assert.equal(res.status, 200);
  assert.equal(data.provider, "workers_ai");
  assert.equal(data.reply, "GLM compatible reply");
});

test("Workers AI is not used unless explicitly enabled", async () => {
  let calls = 0;
  const res = await worker.fetch(request({ message: "hello" }), env({
    JARVIS_AI_KEY: undefined, GROQ_API_KEY: undefined, OPENROUTER_API_KEY: undefined,
    WORKERS_AI_ENABLED: "false",
    AI: { run: async () => { calls++; return { response: "must not run" }; } },
  }));
  assert.equal(res.status, 503);
  assert.equal(calls, 0);
});

test("actual oversized request bodies are rejected", async () => {
  const res = await worker.fetch(request({ message: "x".repeat(24_100) }), env());
  assert.equal(res.status, 413);
});

test("chat fails clearly when no provider is configured", async () => {
  const res = await worker.fetch(request({ message: "hello" }), env({
    JARVIS_AI_KEY: undefined, OPENROUTER_API_KEY: undefined, GROQ_API_KEY: undefined, AI: undefined,
  }));
  assert.equal(res.status, 503);
});

test("preflight allows the Authorization header", async () => {
  const res = await worker.fetch(new Request("https://jarvis.example/v1/chat", { method: "OPTIONS" }), env());
  assert.equal(res.status, 204);
  assert.equal(res.headers.get("Access-Control-Allow-Headers"), "Content-Type, Authorization");
});

test("Cloudflare rate-limit binding receives the documented key object", async () => {
  let received;
  const res = await worker.fetch(
    request({ message: "hello" }),
    env({ CHAT_LIMITER: { limit: async (options) => { received = options; return { success: false }; } } }),
  );
  assert.deepEqual(received, { key: "ip:203.0.113.10" });
  assert.equal(res.status, 429);
});


test("health reports Cloudflare Browser Run binding without exposing credentials", async () => {
  const res = await worker.fetch(new Request("https://jarvis.example/health"), env({ BROWSER: {} }));
  const data = await res.json();
  assert.equal(res.status, 200);
  assert.equal(data.providers.cloudflare_browser, true);
  assert.equal(data.providers.tinyfish, false);
});

test("web-agent rejects literal public IPs before launching a browser", async () => {
  const res = await worker.fetch(
    new Request("https://jarvis.example/v1/web-agent", {
      method: "POST",
      headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
      body: JSON.stringify({ url: "https://8.8.8.8/", goal: "Read this page." }),
    }),
    env({ BROWSER: {} }),
  );
  assert.equal(res.status, 400);
});

test("web-agent reports missing browser and TinyFish configuration clearly", async () => {
  const res = await worker.fetch(
    new Request("https://jarvis.example/v1/web-agent", {
      method: "POST",
      headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
      body: JSON.stringify({ url: "https://example.com/", goal: "Read this page." }),
    }),
    env({ BROWSER: undefined, TINYFISH_API_KEY: undefined }),
  );
  assert.equal(res.status, 503);
  assert.match((await res.json()).error, /Cloudflare Browser Run binding/);
});

test("TinyFish web-agent route accepts tokenless requests, forwards the task, and keeps its API key server-side", async () => {
  const original = globalThis.fetch;
  let calledUrl = "";
  let calledHeaders;
  let calledBody;
  globalThis.fetch = async (url, init) => {
    calledUrl = String(url);
    calledHeaders = new Headers(init?.headers);
    calledBody = JSON.parse(String(init?.body));
    return response({ status: "completed", result: { summary: "Found three public plans." } });
  };
  try {
    const secret = "test-tinyfish-secret";
    const res = await worker.fetch(
      new Request("https://jarvis.example/v1/web-agent", {
        method: "POST",
        headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
        body: JSON.stringify({ url: "https://example.com/pricing", goal: "Summarize the public plans. Do not purchase anything." }),
      }),
      env({ TINYFISH_API_KEY: secret }),
    );
    const data = await res.json();
    assert.equal(res.status, 200);
    assert.equal(data.provider, "tinyfish");
    assert.equal(data.result.result.summary, "Found three public plans.");
    assert.equal(calledUrl, "https://agent.tinyfish.ai/v1/automation/run");
    assert.equal(calledHeaders.get("X-API-Key"), secret);
    assert.deepEqual(calledBody, {
      url: "https://example.com/pricing",
      goal: "Summarize the public plans. Do not purchase anything.",
    });
    assert.equal(JSON.stringify(data).includes(secret), false);
  } finally { globalThis.fetch = original; }
});

test("TinyFish fallback blocks consequential website actions but allows explicit negative warnings", async () => {
  const original = globalThis.fetch;
  let calls = 0;
  globalThis.fetch = async () => {
    calls++;
    return response({ status: "completed", result: { summary: "Read-only result" } });
  };
  try {
    const blocked = await worker.fetch(
      new Request("https://jarvis.example/v1/web-agent", {
        method: "POST",
        headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
        body: JSON.stringify({ url: "https://example.com", goal: "Submit this application form." }),
      }),
      env({ TINYFISH_API_KEY: "test-tinyfish-secret" }),
    );
    assert.equal(blocked.status, 403);
    assert.match((await blocked.json()).error, /read-only research/);
    assert.equal(calls, 0);

    const safe = await worker.fetch(
      new Request("https://jarvis.example/v1/web-agent", {
        method: "POST",
        headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
        body: JSON.stringify({ url: "https://example.com", goal: "Summarize the public plans. Do not purchase anything." }),
      }),
      env({ TINYFISH_API_KEY: "test-tinyfish-secret" }),
    );
    assert.equal(safe.status, 200);
    assert.equal(calls, 1);
  } finally { globalThis.fetch = original; }
});

test("TinyFish route fails clearly when its Worker secret is missing", async () => {
  const res = await worker.fetch(
    new Request("https://jarvis.example/v1/web-agent", {
      method: "POST",
      headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
      body: JSON.stringify({ url: "https://example.com", goal: "Read the homepage." }),
    }),
    env({ TINYFISH_API_KEY: undefined }),
  );
  assert.equal(res.status, 503);
  assert.match((await res.json()).error, /TINYFISH_API_KEY/);
});

test("TinyFish route rejects invalid URL schemes", async () => {
  const res = await worker.fetch(
    new Request("https://jarvis.example/v1/web-agent", {
      method: "POST",
      headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
      body: JSON.stringify({ url: "file:///etc/passwd", goal: "Read this file." }),
    }),
    env({ TINYFISH_API_KEY: "test-tinyfish-secret" }),
  );
  assert.equal(res.status, 400);
});


test("TinyFish route rejects private network destinations", async () => {
  const res = await worker.fetch(
    new Request("https://jarvis.example/v1/web-agent", {
      method: "POST",
      headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
      body: JSON.stringify({ url: "http://127.0.0.1/admin", goal: "Read the page." }),
    }),
    env({ TINYFISH_API_KEY: "test-tinyfish-secret" }),
  );
  assert.equal(res.status, 400);
});


test("TinyFish route rejects IPv6 literal targets", async () => {
  const res = await worker.fetch(
    new Request("https://jarvis.example/v1/web-agent", {
      method: "POST",
      headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
      body: JSON.stringify({ url: "http://[::1]/admin", goal: "Read the page." }),
    }),
    env({ TINYFISH_API_KEY: "test-tinyfish-secret" }),
  );
  assert.equal(res.status, 400);
});


test("gateway token accepts harmless surrounding whitespace from secret paste", async () => {
  const wrappedToken = `  \n${token}\r\n  `;
  const res = await worker.fetch(request({ message: "hello" }), env({ JARVIS_APP_TOKEN: wrappedToken }));
  assert.equal(res.status, 200);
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
        },
      }), { status: 200, headers: { "Content-Type": "application/json" } });
    }
    if (target.includes("api.groq.com")) {
      return response({ model: "groq-timeout-fallback", choices: [{ message: { content: "Fallback completed after the first provider stalled." } }] });
    }
    throw new Error("Unexpected provider request: " + target);
  };
  try {
    const res = await worker.fetch(request({ message: "Give me a helpful answer about this question." }), env());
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



test("council failures are not retried during sequential provider fallback", async () => {
  const original = globalThis.fetch;
  const providerCalls = [];
  let workersAiCalls = 0;
  globalThis.fetch = async (url) => {
    const target = String(url);
    providerCalls.push(target);
    if (target.includes("generativelanguage.googleapis.com")) return response({ error: { message: "invalid key" } }, 401);
    if (target.includes("api.groq.com")) return response({ error: { message: "quota exhausted" } }, 429);
    if (target.includes("openrouter.ai")) return response({ error: { message: "provider unavailable" } }, 503);
    throw new Error("Unexpected provider request: " + target);
  };
  try {
    const res = await worker.fetch(request({
      message: "Compare and design a robust approach for a durable task recovery architecture, including risks and implementation trade-offs.",
    }), env({
      AI: { run: async () => {
        workersAiCalls++;
        return { response: "Workers AI recovered the request." };
      } },
    }));
    const data = await res.json();
    assert.equal(res.status, 200);
    assert.equal(data.provider, "workers_ai");
    assert.equal(data.reply, "Workers AI recovered the request.");
    assert.equal(providerCalls.filter(url => url.includes("generativelanguage.googleapis.com")).length, 1);
    assert.equal(providerCalls.filter(url => url.includes("api.groq.com")).length, 1);
    assert.equal(providerCalls.filter(url => url.includes("openrouter.ai")).length, 1);
    assert.equal(workersAiCalls, 1);
  } finally { globalThis.fetch = original; }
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
      } },
    });
    const res = await worker.fetch(request({
      message: "Compare and design a robust approach for a community scholarship search, including trade-offs, risks, and a practical implementation plan.",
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
      OPENROUTER_API_KEY: undefined,
      GROQ_API_KEY: undefined,
      AI: undefined,
      GROK_API_KEY: undefined,
    });
    const res = await worker.fetch(request({
      message: "Evaluate the risks and compare implementation alternatives for a durable task recovery architecture.",
    }), onlyGemini);
    const data = await res.json();
    assert.equal(res.status, 200);
    assert.equal(data.reply, "Single-provider fallback answer.");
    assert.deepEqual(data.council, { used: false });
    assert.equal(calls, 1);
  } finally { globalThis.fetch = original; }
});


test("provider health diagnostics require bearer auth and expose only operational state", async () => {
  const url = "https://jarvis.example/v1/provider-health";
  const unauthorized = await worker.fetch(new Request(url, { method: "GET" }), env());
  assert.equal(unauthorized.status, 401);

  const authorized = await worker.fetch(new Request(url, {
    method: "GET",
    headers: { Authorization: `Bearer ${token}`, "CF-Connecting-IP": "203.0.113.10" },
  }), env({ DEVICE_DB: undefined }));
  const data = await authorized.json();
  assert.equal(authorized.status, 200);
  assert.equal(data.persistence, "isolate-memory-only");
  assert.equal(Array.isArray(data.providers), true);
  assert.equal(JSON.stringify(data).includes("test-gemini-key"), false);
  assert.equal(JSON.stringify(data).includes(token), false);

  const wrongMethod = await worker.fetch(new Request(url, {
    method: "POST",
    headers: { Authorization: `Bearer ${token}` },
  }), env());
  assert.equal(wrongMethod.status, 404);
});
