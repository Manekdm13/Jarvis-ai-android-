import { spawn } from "node:child_process";

const host = "127.0.0.1";
const port = 8799;
const origin = `http://${host}:${port}`;
const isWindows = process.platform === "win32";
const command = isWindows ? "npx.cmd" : "npx";
const child = spawn(command, [
  "wrangler", "dev",
  "--local",
  "--config", "wrangler.egress-test.toml",
  "--ip", host,
  "--port", String(port),
  "--log-level", "error",
], {
  // Keep Wrangler and Workerd in one POSIX process group so teardown can stop
  // the entire local runtime instead of only terminating the Wrangler wrapper.
  detached: !isWindows,
  stdio: ["ignore", "pipe", "pipe"],
  env: { ...process.env, WRANGLER_SEND_METRICS: "false" },
});

let logs = "";
let spawnError = null;
const MAX_LOG_CHARS = 32 * 1024;
function captureLog(chunk) {
  logs = (logs + chunk.toString()).slice(-MAX_LOG_CHARS);
}
child.once("error", (error) => { spawnError = error; });
child.stdout.on("data", captureLog);
child.stderr.on("data", captureLog);

function delay(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function waitForRuntime() {
  const deadline = Date.now() + 45_000;
  while (Date.now() < deadline) {
    if (spawnError) {
      throw new Error(`Wrangler could not start: ${spawnError.message}.\n${logs}`);
    }
    if (child.exitCode !== null || child.signalCode !== null) {
      throw new Error(`Wrangler exited before startup (code ${child.exitCode}, signal ${child.signalCode}).\n${logs}`);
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
  const pinnedResponse = await fetch(origin + "/smoke-pinned?target=https%3A%2F%2Fexample.com%2F", {
    signal: AbortSignal.timeout(20_000),
  });
  const pinnedBody = await pinnedResponse.json();
  if (!pinnedResponse.ok ||
      pinnedBody.finalUrl !== "https://example.com/" ||
      pinnedBody.httpStatus !== 200 ||
      pinnedBody.title !== "Trusted pinned title" ||
      pinnedBody.text !== "Visible pinned heading Visible pinned paragraph" ||
      /SECRET_/.test(String(pinnedBody.title) + " " + String(pinnedBody.text))) {
    throw new Error(`Workerd returned an unexpected pinned egress HTML result: ${JSON.stringify(pinnedBody)}\\n${logs}`);
  }
  process.stdout.write("Workerd egress helper + pinned VPC client + OIDC/nonce request + HTML sanitization passed.\\n");
} finally {
  const hasExited = () => child.exitCode !== null || child.signalCode !== null;
  const waitForExit = () => hasExited()
    ? Promise.resolve()
    : new Promise((resolve) => child.once("exit", resolve));

  if (child.pid !== undefined) {
    if (isWindows) {
      child.kill("SIGTERM");
    } else {
      try { process.kill(-child.pid, "SIGTERM"); } catch { /* Process group may already be gone. */ }
    }
    await Promise.race([waitForExit(), delay(3_000)]);

    // Also kill descendants if Wrangler exits before its Workerd child.
    if (isWindows) {
      if (!hasExited()) child.kill("SIGKILL");
    } else {
      try { process.kill(-child.pid, "SIGKILL"); } catch { /* Process group may already be gone. */ }
    }
    await Promise.race([waitForExit(), delay(2_000)]);
  }
  child.stdout?.destroy();
  child.stderr?.destroy();
}
