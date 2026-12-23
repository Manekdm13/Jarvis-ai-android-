import { spawn } from "node:child_process";

const host = "127.0.0.1";
const port = 8799;
const origin = `http://${host}:${port}`;
const command = process.platform === "win32" ? "npx.cmd" : "npx";
const child = spawn(command, [
  "wrangler", "dev",
  "--local",
  "--config", "wrangler.egress-test.toml",
  "--ip", host,
  "--port", String(port),
  "--log-level", "error",
], {
  stdio: ["ignore", "pipe", "pipe"],
  env: { ...process.env, WRANGLER_SEND_METRICS: "false" },
});

let logs = "";
child.stdout.on("data", (chunk) => { logs += chunk.toString(); });
child.stderr.on("data", (chunk) => { logs += chunk.toString(); });

function delay(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function waitForRuntime() {
  const deadline = Date.now() + 45_000;
  while (Date.now() < deadline) {
    if (child.exitCode !== null) {
      throw new Error(`Wrangler exited before startup (code ${child.exitCode}).\n${logs}`);
    }
    try {
      const response = await fetch(origin + "/ready", {
        signal: AbortSignal.timeout(2_000),
      });
      return response;
    } catch {
      await delay(500);
    }
  }
  throw new Error(`Timed out starting local Workerd.\n${logs}`);
}

try {
  const ready = await waitForRuntime();
  if (!ready.ok) throw new Error(`Workerd readiness endpoint returned ${ready.status}.`);
  const response = await fetch(origin + "/smoke?target=https%3A%2F%2Fexample.com%2F", {
    signal: AbortSignal.timeout(20_000),
  });
  const body = await response.json();
  if (!response.ok) {
    throw new Error(`Workerd fixture runtime smoke failed (${response.status}): ${JSON.stringify(body)}\n${logs}`);
  }
  if (body.finalUrl !== "https://example.com/" ||
      body.httpStatus !== 200 ||
      body.title !== "Controlled JARVIS page" ||
      typeof body.text !== "string" ||
      !body.text.includes("Workerd fixture page") ||
      body.text.includes("must not leak")) {
    throw new Error(`Workerd returned an unexpected egress-helper result: ${JSON.stringify(body)}`);
  }
  process.stdout.write("Workerd egress helper + DoH parsing + HTML extraction runtime smoke passed.\\n");
} finally {
  child.kill("SIGTERM");
  await Promise.race([
    new Promise((resolve) => child.once("exit", resolve)),
    delay(5_000),
  ]);
}
