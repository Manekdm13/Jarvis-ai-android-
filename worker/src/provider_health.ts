export type ProviderHealthName = "openai" | "gemini" | "openrouter" | "groq" | "workers_ai" | "grok";

type Statement = {
  bind(...values: unknown[]): Statement;
  run(): Promise<unknown>;
  first<T = Record<string, unknown>>(columnName?: string): Promise<T | null>;
};
export type ProviderHealthDb = { prepare(query: string): Statement };

type HealthRow = {
  config_fingerprint: string;
  status: "healthy" | "cooldown" | "disabled";
  failure_count: number;
  cooldown_until_ms: number | null;
  last_error_class: string | null;
  last_latency_ms: number | null;
  last_success_at_ms: number | null;
};

type HealthState = {
  configFingerprint: string;
  status: "healthy" | "cooldown" | "disabled";
  failureCount: number;
  cooldownUntilMs: number | null;
  lastErrorClass: string | null;
  lastLatencyMs: number | null;
  lastSuccessAtMs: number | null;
};

const processFallback = new Map<string, HealthState>();
const MAX_COOLDOWN_MS = 5 * 60_000;

export function classifyProviderFailure(error: unknown): "auth" | "rate_limit" | "transient" | "provider_error" {
  const message = error instanceof Error ? error.message : String(error);
  const status = message.match(/HTTP\s+(\d{3})/i)?.[1];
  // Google AI Studio can return HTTP 400 for API_KEY_INVALID; treat it as a
  // credential failure so the gateway does not keep retrying a known-bad key.
  if (status === "401" || status === "403" || /API_KEY_INVALID|invalid api key|api key not valid|invalid credential/i.test(message)) return "auth";
  if (status === "429") return "rate_limit";
  if (status && Number(status) >= 500) return "transient";
  if (/timed out|timeout|network|fetch failed|connection reset|temporar/i.test(message)) return "transient";
  return "provider_error";
}

export function providerCooldownMs(errorClass: ReturnType<typeof classifyProviderFailure>, failureCount: number): number {
  if (errorClass === "auth") return Number.POSITIVE_INFINITY;
  if (errorClass === "rate_limit") return 60_000;
  const exponent = Math.max(0, Math.min(5, failureCount - 1));
  const base = errorClass === "transient" ? 15_000 : 30_000;
  return Math.min(MAX_COOLDOWN_MS, base * (2 ** exponent));
}

export async function providerConfigFingerprint(provider: ProviderHealthName, model: string, credential = ""): Promise<string> {
  const bytes = new TextEncoder().encode(provider + "\n" + model + "\n" + credential);
  const digest = await crypto.subtle.digest("SHA-256", bytes);
  return Array.from(new Uint8Array(digest), byte => byte.toString(16).padStart(2, "0")).join("");
}

function fromRow(row: HealthRow): HealthState {
  return {
    configFingerprint: row.config_fingerprint,
    status: row.status,
    failureCount: Number(row.failure_count) || 0,
    cooldownUntilMs: row.cooldown_until_ms === null ? null : Number(row.cooldown_until_ms),
    lastErrorClass: row.last_error_class,
    lastLatencyMs: row.last_latency_ms === null ? null : Number(row.last_latency_ms),
    lastSuccessAtMs: row.last_success_at_ms === null ? null : Number(row.last_success_at_ms),
  };
}

async function readState(db: ProviderHealthDb | undefined, provider: ProviderHealthName, fingerprint: string): Promise<HealthState | null> {
  // A failed D1 write can leave an older row readable. Prefer the matching
  // isolate state so a stale D1 row cannot erase a newer failure/cooldown.
  const fallback = processFallback.get(provider + ":" + fingerprint);
  if (fallback) return fallback;
  if (db) {
    try {
      const row = await db.prepare(
        "SELECT config_fingerprint, status, failure_count, cooldown_until_ms, last_error_class, last_latency_ms, last_success_at_ms FROM gateway_provider_health WHERE provider = ?",
      ).bind(provider).first<HealthRow>();
      if (row) return fromRow(row);
    } catch { /* A not-yet-applied migration must not break chat; isolate memory remains a fallback. */ }
  }
  return null;
}

async function writeState(db: ProviderHealthDb | undefined, provider: ProviderHealthName, state: HealthState, now: number): Promise<void> {
  if (db) {
    try {
      await db.prepare(
        "INSERT INTO gateway_provider_health (provider, config_fingerprint, status, failure_count, cooldown_until_ms, last_error_class, last_latency_ms, last_success_at_ms, updated_at_ms) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(provider) DO UPDATE SET config_fingerprint = excluded.config_fingerprint, status = excluded.status, failure_count = excluded.failure_count, cooldown_until_ms = excluded.cooldown_until_ms, last_error_class = excluded.last_error_class, last_latency_ms = excluded.last_latency_ms, last_success_at_ms = excluded.last_success_at_ms, updated_at_ms = excluded.updated_at_ms",
      ).bind(
        provider, state.configFingerprint, state.status, state.failureCount,
        state.cooldownUntilMs, state.lastErrorClass, state.lastLatencyMs,
        state.lastSuccessAtMs, now,
      ).run();
      processFallback.delete(provider + ":" + state.configFingerprint);
      return;
    } catch { /* Keep the gateway available if health persistence is temporarily unavailable. */ }
  }
  processFallback.set(provider + ":" + state.configFingerprint, state);
}

export async function providerCanAttempt(
  db: ProviderHealthDb | undefined,
  provider: ProviderHealthName,
  fingerprint: string,
  now = Date.now(),
): Promise<{ allowed: boolean; reason?: string }> {
  const state = await readState(db, provider, fingerprint);
  if (!state) return { allowed: true };
  if (state.configFingerprint !== fingerprint) {
    // A changed credential/model is eligible for a fresh attempt, but is not
    // proven healthy until inference succeeds. Keep the old row untouched;
    // diagnostics compare fingerprints and therefore report the new config
    // as unknown until recordProviderSuccess records a real success.
    return { allowed: true };
  }
  if (state.status === "disabled") return { allowed: false, reason: "provider credentials or configuration need attention" };
  if (state.cooldownUntilMs !== null && state.cooldownUntilMs > now) {
    return { allowed: false, reason: "provider cooldown is active" };
  }
  // Expiry makes the provider eligible for another attempt; it does not
  // prove recovery. Keep the cooldown result visible as "ready" until inference
  // succeeds and recordProviderSuccess writes a healthy state.
  return { allowed: true };
}

export async function recordProviderSuccess(
  db: ProviderHealthDb | undefined,
  provider: ProviderHealthName,
  fingerprint: string,
  latencyMs: number,
  now = Date.now(),
): Promise<void> {
  await writeState(db, provider, {
    configFingerprint: fingerprint, status: "healthy", failureCount: 0,
    cooldownUntilMs: null, lastErrorClass: null,
    lastLatencyMs: Math.max(0, Math.round(latencyMs)), lastSuccessAtMs: now,
  }, now);
}

export async function recordProviderFailure(
  db: ProviderHealthDb | undefined,
  provider: ProviderHealthName,
  fingerprint: string,
  error: unknown,
  now = Date.now(),
): Promise<void> {
  const previous = await readState(db, provider, fingerprint);
  const failureCount = previous?.configFingerprint === fingerprint ? previous.failureCount + 1 : 1;
  const errorClass = classifyProviderFailure(error);
  const cooldown = providerCooldownMs(errorClass, failureCount);
  await writeState(db, provider, {
    configFingerprint: fingerprint,
    status: errorClass === "auth" ? "disabled" : "cooldown",
    failureCount,
    cooldownUntilMs: Number.isFinite(cooldown) ? now + cooldown : null,
    lastErrorClass: errorClass,
    lastLatencyMs: previous?.lastLatencyMs ?? null,
    lastSuccessAtMs: previous?.lastSuccessAtMs ?? null,
  }, now);
}

/** Safe operational view: never includes credentials, prompts, response bodies, or fingerprints. */
export async function providerHealthSummary(
  db: ProviderHealthDb | undefined,
  providers: ProviderHealthName[],
  fingerprints: Partial<Record<ProviderHealthName, string>>,
  now = Date.now(),
): Promise<Array<{ provider: ProviderHealthName; status: string; lastErrorClass: string | null; lastLatencyMs: number | null; cooldownUntilMs: number | null }>> {
  const result = [];
  for (const provider of providers) {
    const fingerprint = fingerprints[provider];
    const state = fingerprint ? await readState(db, provider, fingerprint) : null;
    const currentConfigState = state && state.configFingerprint === fingerprint ? state : null;
    const status = !currentConfigState ? "unknown"
      : currentConfigState.status === "cooldown" && currentConfigState.cooldownUntilMs !== null && currentConfigState.cooldownUntilMs <= now
        ? "ready" : currentConfigState.status;
    result.push({
      provider, status,
      lastErrorClass: currentConfigState?.lastErrorClass ?? null,
      lastLatencyMs: currentConfigState?.lastLatencyMs ?? null,
      cooldownUntilMs: currentConfigState?.cooldownUntilMs ?? null,
    });
  }
  return result;
}


export async function providerHealthStorageMode(db: ProviderHealthDb | undefined): Promise<string> {
  if (!db) return "isolate-memory-only";
  try {
    await db.prepare("SELECT provider FROM gateway_provider_health LIMIT 1").first();
    return "d1";
  } catch {
    return "isolate-memory-fallback";
  }
}
