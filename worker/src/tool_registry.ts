/**
 * Typed, approval-aware tool execution core for JARVIS.
 *
 * Tool implementations are explicit server-owned registrations. User/model text
 * can request a tool by name, but cannot create handlers, grant scopes, or alter
 * retry/idempotency policy. Durable idempotency can be supplied by an external
 * store; the default in-memory store is intentionally process-local.
 */

export type JsonValue =
  | null
  | boolean
  | number
  | string
  | JsonValue[]
  | { [key: string]: JsonValue };

export type ToolProvenance = {
  tool: string;
  version: string;
  requestId: string;
  source: "jarvis-tool-registry" | "jarvis-mission-orchestrator";
  startedAt: string;
  completedAt: string;
  attempts: number;
  idempotency: "hit" | "miss" | "stored" | "not-requested";
};

export type ToolSuccess<T extends JsonValue = JsonValue> = {
  ok: true;
  data: T;
  provenance: ToolProvenance;
};

export type ToolFailure = {
  ok: false;
  error: string;
  provenance: ToolProvenance;
};

export type ToolResult<T extends JsonValue = JsonValue> = ToolSuccess<T> | ToolFailure;

export class ToolExecutionError extends Error {
  readonly retryable: boolean;

  constructor(message: string, retryable = false) {
    super(message);
    this.name = "ToolExecutionError";
    this.retryable = retryable;
  }
}

export interface IdempotencyRecord {
  inputFingerprint: string;
  result: JsonValue;
}

export interface IdempotencyStore {
  get(key: string): Promise<IdempotencyRecord | null>;
  put(key: string, value: IdempotencyRecord): Promise<void>;
}

/** Atomically consumes an owner approval before any consequential side effect. */
export interface OwnerApprovalConsumptionStore {
  consume(approval: OwnerActionApproval): Promise<boolean>;
}

export class MemoryOwnerApprovalConsumptionStore implements OwnerApprovalConsumptionStore {
  private readonly consumed = new Set<string>();
  async consume(approval: OwnerActionApproval): Promise<boolean> {
    if (this.consumed.has(approval.approvalId)) return false;
    this.consumed.add(approval.approvalId);
    return true;
  }
}

export class MemoryIdempotencyStore implements IdempotencyStore {
  private readonly records = new Map<string, IdempotencyRecord>();
  private readonly maxEntries: number;

  constructor(maxEntries = 256) {
    this.maxEntries = maxEntries;
    if (!Number.isInteger(maxEntries) || maxEntries < 1 || maxEntries > 10_000) {
      throw new RangeError("maxEntries must be between 1 and 10000");
    }
  }

  async get(key: string): Promise<IdempotencyRecord | null> {
    const value = this.records.get(key);
    if (!value) return null;
    // Refresh insertion order for a small LRU-like bounded cache.
    this.records.delete(key);
    this.records.set(key, value);
    return value;
  }

  async put(key: string, value: IdempotencyRecord): Promise<void> {
    this.records.delete(key);
    this.records.set(key, value);
    while (this.records.size > this.maxEntries) {
      const oldest = this.records.keys().next().value;
      if (oldest === undefined) break;
      this.records.delete(oldest);
    }
  }
}

export type ToolContext = {
  signal: AbortSignal;
  requestId: string;
  attempt: number;
};

export type ToolDefinition<I extends JsonValue = JsonValue, O extends JsonValue = JsonValue> = {
  name: string;
  version: string;
  description: string;
  requiredScopes: string[];
  timeoutMs: number;
  idempotent: boolean;
  maxAttempts?: number;
  retryDelayMs?: number;
  validate(input: unknown): input is I;
  execute(input: I, context: ToolContext): Promise<O>;
  /** Deterministic postcondition check; a rejected or throwing verifier fails the tool closed. */
  verify?(input: I, output: O): boolean;
  retryOn?(error: unknown): boolean;
};

export type OwnerActionApproval = {
  approvalId: string;
  toolName: string;
  /** Canonical JSON for the exact input reviewed and signed by the owner. */
  inputCanonical: string;
  expiresAt: number;
};

export type ExecuteToolOptions = {
  grantedScopes?: Iterable<string>;
  requestId?: string;
  idempotencyKey?: string;
  signal?: AbortSignal;
  /** Set only by a trusted Worker route after verifying the pinned owner's detached signature. */
  ownerApproval?: OwnerActionApproval;
};

const OWNER_APPROVAL_SCOPE = "owner:approval";
const OWNER_APPROVAL_ACTIONS = new Set([
  "send", "submit", "publish", "accept", "share", "pay", "withdraw", "transfer",
  "purchase", "delete", "remove", "install", "invite", "book", "reserve",
  "subscribe", "grant", "revoke", "apply", "upload", "dispatch", "execute",
  "connect", "authorize",
]);
const OWNER_APPROVAL_NAMESPACES = new Set([
  "marketplace", "google", "payment", "payments", "payout", "payouts",
  "account", "accounts", "device", "external", "client",
]);

/**
 * Consequential tool names must declare owner:approval at registration time.
 * The public chat route deliberately supplies no scopes. Only a future trusted
 * owner-authenticated route may grant this scope after verifying a fresh,
 * action-bound owner signature; model output can never grant it.
 */
function requiresOwnerApprovalScope(name: string, requiredScopes: readonly string[] = []): boolean {
  // An explicit owner:approval scope is itself a security declaration. It must
  // receive the same exact-action validation and durable one-time consumption
  // as names classified by the conservative consequential-action heuristic.
  if (requiredScopes.includes(OWNER_APPROVAL_SCOPE)) return true;
  const parts = name.split(".");
  const action = parts[parts.length - 1];
  if (OWNER_APPROVAL_ACTIONS.has(action)) return true;
  const namespace = parts[0];
  return (OWNER_APPROVAL_NAMESPACES.has(namespace) &&
    (action === "create" || action === "update" || action === "delete" || action === "link")) ||
    (namespace === "google" && action === "write") ||
    (namespace === "device" && action === "change");
}

function stableStringify(value: JsonValue): string {
  if (value === null || typeof value !== "object") return String(JSON.stringify(value));
  if (Array.isArray(value)) return "[" + value.map(stableStringify).join(",") + "]";
  const object = value as { [key: string]: JsonValue };
  return "{" + Object.keys(object).sort().map((key) =>
    JSON.stringify(key) + ":" + stableStringify(object[key])
  ).join(",") + "}";
}

function validateOwnerActionApproval(
  name: string,
  input: unknown,
  options: ExecuteToolOptions,
  requiredScopes: readonly string[] = [],
): string | null {
  if (!requiresOwnerApprovalScope(name, requiredScopes)) return null;
  const approval = options.ownerApproval;
  if (!approval || approval.toolName !== name ||
      approval.inputCanonical !== stableStringify(input as JsonValue) ||
      !/^[A-Za-z0-9._:-]{8,96}$/.test(approval.approvalId) ||
      !Number.isSafeInteger(approval.expiresAt) ||
      approval.expiresAt <= Date.now() ||
      approval.expiresAt > Date.now() + 5 * 60 * 1000) {
    return "A fresh owner approval bound to this exact tool and input is required.";
  }
  return null;
}

function safeMessage(error: unknown): string {
  const message = error instanceof Error ? error.message : "Tool execution failed.";
  return message.replace(/[\r\n\t]+/g, " ").slice(0, 500) || "Tool execution failed.";
}

export class ToolRegistry {
  private readonly definitions = new Map<string, ToolDefinition>();
  private readonly idempotencyStore: IdempotencyStore;
  private readonly ownerApprovalStore?: OwnerApprovalConsumptionStore;

  constructor(
    idempotencyStore: IdempotencyStore = new MemoryIdempotencyStore(),
    ownerApprovalStore?: OwnerApprovalConsumptionStore,
  ) {
    this.idempotencyStore = idempotencyStore;
    this.ownerApprovalStore = ownerApprovalStore;
  }

  register<I extends JsonValue, O extends JsonValue>(definition: ToolDefinition<I, O>): void {
    if (!/^[a-z][a-z0-9]*(?:\.[a-z][a-z0-9]*){1,4}$/.test(definition.name)) {
      throw new TypeError("Tool names must use a lowercase dotted identifier.");
    }
    if (this.definitions.has(definition.name)) {
      throw new TypeError("Tool is already registered: " + definition.name);
    }
    if (!definition.version.trim() || !definition.description.trim()) {
      throw new TypeError("Tool version and description are required.");
    }
    if (!Number.isInteger(definition.timeoutMs) || definition.timeoutMs < 50 || definition.timeoutMs > 120_000) {
      throw new RangeError("Tool timeout must be between 50 and 120000 milliseconds.");
    }
    const attempts = definition.maxAttempts ?? 1;
    if (!Number.isInteger(attempts) || attempts < 1 || attempts > 3) {
      throw new RangeError("Tool maxAttempts must be between 1 and 3.");
    }
    if (!Array.isArray(definition.requiredScopes) ||
        !definition.requiredScopes.every((scope) => typeof scope === "string" && /^[a-z][a-z0-9:_-]{1,63}$/.test(scope))) {
      throw new TypeError("Tool requiredScopes must contain valid scope identifiers.");
    }
    if (requiresOwnerApprovalScope(definition.name) &&
        !definition.requiredScopes.includes(OWNER_APPROVAL_SCOPE)) {
      throw new TypeError(
        "Consequential tools must require the owner:approval scope; it is granted only by a trusted owner-authenticated route."
      );
    }
    this.definitions.set(definition.name, definition as ToolDefinition);
  }

  list(): Array<Pick<ToolDefinition, "name" | "version" | "description" | "requiredScopes" | "idempotent"> & {
    hasPostconditionVerifier: boolean;
  }> {
    return [...this.definitions.values()].map((definition) => ({
      name: definition.name,
      version: definition.version,
      description: definition.description,
      requiredScopes: [...definition.requiredScopes],
      idempotent: definition.idempotent,
      hasPostconditionVerifier: typeof definition.verify === "function",
    }));
  }

  /**
   * Check a proposed tool call without running it. Mission orchestration uses
   * this to validate every statically knowable step before the first side effect.
   * Inputs containing prior-step result references defer schema validation until
   * those references have been safely resolved.
   */
  preflight(
    name: string,
    input: unknown,
    options: ExecuteToolOptions = {},
    deferInputValidation = false,
  ): { ok: true } | { ok: false; error: string } {
    const definition = this.definitions.get(name);
    if (!definition) return { ok: false, error: "Tool is not registered." };
    if (!deferInputValidation) {
      try {
        if (!definition.validate(input)) {
          return { ok: false, error: "Tool input failed schema validation." };
        }
      } catch {
        return { ok: false, error: "Tool input failed schema validation." };
      }
    }
    const granted = new Set(options.grantedScopes || []);
    if (!definition.requiredScopes.every((scope) => granted.has(scope))) {
      return { ok: false, error: "Tool authorization denied: required permission is not granted." };
    }
    const approvalError = validateOwnerActionApproval(name, input, options, definition.requiredScopes);
    if (approvalError) return { ok: false, error: approvalError };
    return { ok: true };
  }

  async execute<T extends JsonValue = JsonValue>(
    name: string,
    input: unknown,
    options: ExecuteToolOptions = {},
  ): Promise<ToolResult<T>> {
    const definition = this.definitions.get(name);
    const started = new Date();
    const requestId = options.requestId && /^[A-Za-z0-9._:-]{1,96}$/.test(options.requestId)
      ? options.requestId : crypto.randomUUID();
    let attempts = 0;
    let idempotency: ToolProvenance["idempotency"] = "not-requested";
    const provenance = (): ToolProvenance => ({
      tool: name,
      version: definition?.version || "unknown",
      requestId,
      source: "jarvis-tool-registry",
      startedAt: started.toISOString(),
      completedAt: new Date().toISOString(),
      attempts,
      idempotency,
    });
    const fail = (message: string): ToolFailure => ({ ok: false, error: message, provenance: provenance() });

    if (!definition) return fail("Tool is not registered.");
    if (!definition.validate(input)) return fail("Tool input failed schema validation.");

    const granted = new Set(options.grantedScopes || []);
    if (!definition.requiredScopes.every((scope) => granted.has(scope))) {
      return fail("Tool authorization denied: required permission is not granted.");
    }
    const approvalError = validateOwnerActionApproval(name, input, options, definition.requiredScopes);
    if (approvalError) return fail(approvalError);

    // Consume only after all local validation/authorization checks, but before
    // idempotency reads or tool execution. Missing/unavailable durable storage
    // fails closed. A failed downstream action still consumes the approval.
    if (requiresOwnerApprovalScope(name, definition.requiredScopes)) {
      if (!this.ownerApprovalStore || !options.ownerApproval) {
        return fail("Durable one-time owner approval storage is unavailable; consequential execution is blocked.");
      }
      try {
        const consumed = await this.ownerApprovalStore.consume(options.ownerApproval);
        if (!consumed) return fail("Owner approval was already consumed; obtain a fresh approval.");
      } catch {
        return fail("Owner approval storage is unavailable; consequential execution was not started.");
      }
      if (options.signal?.aborted) return fail("Tool execution was cancelled.");
    }

    const maxAttempts = definition.idempotent ? (definition.maxAttempts ?? 1) : 1;
    const idempotencyKey = options.idempotencyKey;
    const cacheKey = idempotencyKey && /^[A-Za-z0-9._:-]{1,128}$/.test(idempotencyKey)
      ? definition.name + ":" + idempotencyKey : null;
    const inputFingerprint = stableStringify(input as JsonValue);

    if (idempotencyKey && !cacheKey) return fail("Invalid idempotency key.");
    if (options.signal?.aborted) return fail("Tool execution was cancelled.");

    if (cacheKey && definition.idempotent) {
      let previous: IdempotencyRecord | null;
      try {
        previous = await this.idempotencyStore.get(cacheKey);
      } catch {
        return fail("Idempotency storage is unavailable; tool execution was not started.");
      }
      // Cancellation may happen while durable idempotency storage is being read.
      // Never report a cached success after the owning mission has been cancelled.
      if (options.signal?.aborted) return fail("Tool execution was cancelled.");
      if (previous) {
        if (previous.inputFingerprint !== inputFingerprint) {
          return fail("Idempotency key was already used with different input.");
        }
        if (definition.verify) {
          let verified = false;
          try { verified = definition.verify(input, previous.result); } catch { verified = false; }
          if (!verified) return fail("Cached tool output failed verification; mission execution stopped.");
        }
        if (options.signal?.aborted) return fail("Tool execution was cancelled.");
        idempotency = "hit";
        return { ok: true, data: previous.result as T, provenance: provenance() };
      }
      idempotency = "miss";
    }

    for (let attempt = 1; attempt <= maxAttempts; attempt += 1) {
      if (options.signal?.aborted) return fail("Tool execution was cancelled.");
      attempts = attempt;
      const controller = new AbortController();
      let timer: ReturnType<typeof setTimeout> | undefined;
      let abortListener: (() => void) | undefined;
      try {
        const timeout = new Promise<never>((_, reject) => {
          timer = setTimeout(() => {
            controller.abort();
            reject(new ToolExecutionError("Tool timed out.", true));
          }, definition.timeoutMs);
        });
        const cancellation = new Promise<never>((_, reject) => {
          if (!options.signal) return;
          abortListener = () => {
            controller.abort();
            reject(new ToolExecutionError("Tool execution was cancelled."));
          };
          if (options.signal.aborted) abortListener();
          else options.signal.addEventListener("abort", abortListener, { once: true });
        });
        const execution = definition.execute(input, { signal: controller.signal, requestId, attempt });
        const data = await Promise.race([execution, timeout, cancellation]);
        if (options.signal?.aborted) return fail("Tool execution was cancelled.");
        if (definition.verify) {
          let verified = false;
          try { verified = definition.verify(input, data); } catch { verified = false; }
          if (!verified) return fail("Tool output failed verification; mission execution stopped.");
        }
        if (cacheKey && definition.idempotent) {
          await this.idempotencyStore.put(cacheKey, { inputFingerprint, result: data });
          if (options.signal?.aborted) return fail("Tool execution was cancelled.");
          idempotency = "stored";
        }
        if (options.signal?.aborted) return fail("Tool execution was cancelled.");
        return { ok: true, data: data as T, provenance: provenance() };
      } catch (error) {
        const retryable = definition.retryOn
          ? definition.retryOn(error)
          : error instanceof ToolExecutionError && error.retryable;
        if (options.signal?.aborted) return fail("Tool execution was cancelled.");
        if (!retryable || attempt >= maxAttempts) return fail(safeMessage(error));
        const delay = Math.min(definition.retryDelayMs ?? 100, 1000);
        if (delay > 0) await new Promise((resolve) => setTimeout(resolve, delay));
      } finally {
        if (timer !== undefined) clearTimeout(timer);
        if (abortListener) options.signal?.removeEventListener("abort", abortListener);
      }
    }
    return fail("Tool execution failed.");
  }
}
