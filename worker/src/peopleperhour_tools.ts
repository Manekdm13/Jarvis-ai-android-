import { ToolExecutionError, type JsonValue, type ToolRegistry } from "./tool_registry.ts";

export interface PeoplePerHourEnv {
  PPH_API_KEY?: string;
  PPH_SANDBOX_ENABLED?: string;
}

type PphRecord = Record<string, unknown>;
type PphResult = { status: number; data: unknown; requestId: string | null };
type FetchLike = typeof fetch;

const LIVE_ORIGIN = "https://www.peopleperhour.com/v3";
const SANDBOX_ORIGIN = "https://www.peopleperhour.com/v3/sandbox";
const IDEMPOTENCY_PATTERN = /^[A-Za-z0-9._-]{8,128}$/;
const CURRENCY_PATTERN = /^[A-Z]{3}$/;

function isRecord(value: unknown): value is PphRecord {
  return Boolean(value && typeof value === "object" && !Array.isArray(value));
}

function cleanText(value: unknown, min: number, max: number): value is string {
  return typeof value === "string" && value.trim().length >= min &&
    value.trim().length <= max && !/[\u0000-\u0008\u000b\u000c\u000e-\u001f]/.test(value);
}

function validMoney(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value) &&
    value >= 0 && Math.abs(value * 100 - Math.round(value * 100)) < 1e-8;
}

function getData(payload: unknown): unknown {
  if (!isRecord(payload) || !Object.hasOwn(payload, "data")) return payload;
  return payload.data;
}

function getRequestId(headers: Headers): string | null {
  return headers.get("X-Request-Id") || headers.get("Request-Id") || null;
}

function toSafeProviderError(status: number, payload: unknown, retryAfter: string | null): ToolExecutionError {
  const record = isRecord(payload) ? payload : {};
  const firstFieldError = Array.isArray(record.errors)
    ? record.errors.find(item => isRecord(item) && cleanText(item.detail, 1, 180))
    : null;
  const title = cleanText(record.title, 1, 160) ? record.title :
    cleanText(record.error, 1, 160) ? record.error :
    isRecord(firstFieldError) && cleanText(firstFieldError.detail, 1, 180)
      ? firstFieldError.detail : "PeoplePerHour API request failed.";
  const requestId = cleanText(record.request_id, 1, 128) ? " Request ID: " + record.request_id : "";
  const retry = status === 429 && retryAfter ? " Retry after " + retryAfter + " seconds." : "";
  return new ToolExecutionError(title.slice(0, 180) + requestId + retry, false);
}

export class PeoplePerHourClient {
  private readonly apiKey: string | undefined;
  private readonly sandboxEnabled: boolean;
  private readonly fetcher: FetchLike;
  private sandboxToken: string | null = null;
  private sandboxTokenExpiresAt = 0;

  constructor(env: PeoplePerHourEnv, fetcher: FetchLike = fetch) {
    this.apiKey = env.PPH_API_KEY?.trim() || undefined;
    this.sandboxEnabled = env.PPH_SANDBOX_ENABLED === "true";
    this.fetcher = fetcher;
  }

  get configured(): boolean {
    return Boolean(this.apiKey || this.sandboxEnabled);
  }

  get mode(): "live" | "sandbox" | "not_configured" {
    return this.apiKey ? "live" : this.sandboxEnabled ? "sandbox" : "not_configured";
  }

  private async getBearerToken(signal?: AbortSignal): Promise<string> {
    if (this.apiKey) return this.apiKey;
    if (!this.sandboxEnabled) {
      throw new ToolExecutionError("PeoplePerHour is not connected. Add PPH_API_KEY as a Worker secret or explicitly enable sandbox mode.", false);
    }
    if (this.sandboxToken && Date.now() < this.sandboxTokenExpiresAt) return this.sandboxToken;
    const response = await this.fetcher(SANDBOX_ORIGIN + "/credentials", {
      method: "POST",
      headers: { "Accept": "application/json" },
      signal,
    });
    const text = await response.text();
    let body: unknown = null;
    try { body = text ? JSON.parse(text) : null; } catch { /* handled below */ }
    const data = getData(body);
    if (!response.ok || !isRecord(data) || !cleanText(data.token, 8, 4096)) {
      throw toSafeProviderError(response.status, body, response.headers.get("Retry-After"));
    }
    this.sandboxToken = data.token;
    this.sandboxTokenExpiresAt = Date.now() + 8 * 60 * 1000;
    return data.token;
  }

  async uploadMessageFile(
    filename: string,
    content: string,
    signal?: AbortSignal,
  ): Promise<{ uploadId: string; filename: string }> {
    if (!/^[A-Za-z0-9][A-Za-z0-9._-]{0,100}\.csv$/i.test(filename)) {
      throw new ToolExecutionError("PeoplePerHour delivery filename is invalid.", false);
    }
    const bytes = new TextEncoder().encode(content);
    if (bytes.byteLength < 1 || bytes.byteLength > 50_000) {
      throw new ToolExecutionError("Only non-empty CSV deliverables up to 50 KB can be uploaded by this workflow.", false);
    }
    const token = await this.getBearerToken(signal);
    const origin = this.apiKey ? LIVE_ORIGIN : SANDBOX_ORIGIN;
    const ownedFileBuffer = new ArrayBuffer(bytes.byteLength);
    new Uint8Array(ownedFileBuffer).set(bytes);
    const form = new FormData();
    form.set("purpose", "message");
    form.set("file", new Blob([ownedFileBuffer], { type: "text/csv" }), filename);
    let response: Response;
    try {
      response = await this.fetcher(origin + "/uploads", {
        method: "POST",
        headers: { "Accept": "application/json", "Authorization": "Bearer " + token },
        body: form,
        ...(signal ? { signal } : {}),
        redirect: "error",
      });
    } catch {
      throw new ToolExecutionError("PeoplePerHour upload outcome is unknown. Check the WorkStream/account before creating another upload.", false);
    }
    const text = await response.text();
    if (text.length > 64 * 1024) throw new ToolExecutionError("PeoplePerHour upload response exceeded its size limit.", false);
    let payload: unknown = null;
    try { payload = text ? JSON.parse(text) : null; } catch {
      throw new ToolExecutionError("PeoplePerHour upload returned a non-JSON response.", false);
    }
    if (!response.ok) throw toSafeProviderError(response.status, payload, response.headers.get("Retry-After"));
    const data = getData(payload);
    const uploadId = isRecord(data)
      ? (cleanText(data.id, 8, 128) ? data.id :
        cleanText(data.upload_id, 8, 128) ? data.upload_id : null)
      : null;
    const confirmedFilename = isRecord(data) && data.name !== undefined ? data.name : filename;
    if (!uploadId || !isRecord(data) ||
        (data.purpose !== undefined && data.purpose !== "message") ||
        !isSafeCsvFilename(confirmedFilename)) {
      const keys = isRecord(data) ? Object.keys(data).sort().join(",") : "non-object";
      const purpose = isRecord(data) && typeof data.purpose === "string" ? data.purpose : "not-returned";
      throw new ToolExecutionError(
        "PeoplePerHour upload response could not be safely confirmed (fields: " + keys +
        "; purpose: " + purpose + "). No WorkStream message was sent.",
        false,
      );
    }
    return { uploadId, filename: confirmedFilename };
  }

  async request(
    method: "GET" | "POST",
    path: string,
    options: { query?: Record<string, string | number | boolean | undefined>; body?: PphRecord; idempotencyKey?: string; signal?: AbortSignal } = {},
  ): Promise<PphResult> {
    if (!/^\/[a-z0-9_./-]{1,180}$/i.test(path) || path.includes("..")) {
      throw new ToolExecutionError("PeoplePerHour request path is invalid.", false);
    }
    if (options.idempotencyKey && !IDEMPOTENCY_PATTERN.test(options.idempotencyKey)) {
      throw new ToolExecutionError("PeoplePerHour idempotency key is invalid.", false);
    }
    const token = await this.getBearerToken(options.signal);
    const origin = this.apiKey ? LIVE_ORIGIN : SANDBOX_ORIGIN;
    const url = new URL(origin + path);
    for (const [key, value] of Object.entries(options.query || {})) {
      if (value !== undefined) url.searchParams.set(key, String(value));
    }
    if (url.origin !== "https://www.peopleperhour.com" || !url.pathname.startsWith("/v3/")) {
      throw new ToolExecutionError("PeoplePerHour API destination failed its origin check.", false);
    }
    const headers = new Headers({
      "Accept": "application/json",
      "Authorization": "Bearer " + token,
    });
    if (options.body) headers.set("Content-Type", "application/json; charset=utf-8");
    if (options.idempotencyKey) headers.set("Idempotency-Key", options.idempotencyKey);
    let response: Response;
    try {
      response = await this.fetcher(url.toString(), {
        method,
        headers,
        ...(options.body ? { body: JSON.stringify(options.body) } : {}),
        ...(options.signal ? { signal: options.signal } : {}),
        redirect: "error",
      });
    } catch (error) {
      if (options.signal?.aborted) throw new ToolExecutionError("PeoplePerHour request was cancelled.", false);
      throw new ToolExecutionError("PeoplePerHour network outcome is unknown. Reconcile the resource before retrying; do not create a new idempotency key.", false);
    }
    const text = response.status === 204 ? "" : await response.text();
    if (text.length > 1_048_576) throw new ToolExecutionError("PeoplePerHour response exceeded the 1 MiB limit.", false);
    let payload: unknown = null;
    try { payload = text ? JSON.parse(text) : null; } catch {
      throw new ToolExecutionError("PeoplePerHour returned a non-JSON response.", false);
    }
    if (!response.ok) {
      throw toSafeProviderError(response.status, payload, response.headers.get("Retry-After"));
    }
    return { status: response.status, data: getData(payload), requestId: getRequestId(response.headers) };
  }
}

type SearchInput = {
  q: string;
  limit?: number;
  page?: number;
  sort?: "relevance" | "popularity" | "latest" | "ending" | "budget";
  pricing?: "fixed_price" | "hourly";
  open?: boolean;
  location_type?: "remote" | "onsite";
  feature?: "urgent" | "no_proposals" | "prefunded" | "featured" | "high_value";
};

type ProposalListInput = {
  project_id?: number;
  status?: "pending" | "accepted" | "declined" | "cancelled" | "processing";
  limit?: number;
  page?: number;
};
type WorkstreamsInput = { limit?: number; page?: number };
type WorkstreamReadInput = { workstream_id: number };
type InvoiceReadInput = { invoice_id: number };
type DeliverableInput = {
  workstream_id: number;
  artifact_id: string;
  message: string;
  idempotency_key: string;
};
type InvoiceItemInput = {
  unit: "fixed" | "hour";
  description: string;
  net_amount: number;
  from_date: string;
  to_date: string;
  hours?: number;
  unit_price?: number;
};
type InvoiceInput = {
  workstream_id: number;
  message?: string;
  items: InvoiceItemInput[];
  idempotency_key: string;
};
type ProposalPreparationInput = Omit<ProposalInput, "idempotency_key">;
type InvoicePreparationInput = Omit<InvoiceInput, "idempotency_key">;
type DeliverablePreparationInput = Omit<DeliverableInput, "idempotency_key">;
type ProposalItem = { description: string; cost: number };
type ProposalInput = {
  project_id: number;
  description: string;
  amount: number;
  deposit: number;
  currency: string;
  unit: "fixed" | "hour";
  items?: ProposalItem[];
  idempotency_key: string;
};

function validateSearchInput(value: unknown): value is SearchInput {
  if (!isRecord(value) || Object.keys(value).some(key => ![
    "q", "limit", "page", "sort", "pricing", "open", "location_type", "feature",
  ].includes(key)) || !cleanText(value.q, 1, 160)) return false;
  if (value.limit !== undefined && (!Number.isInteger(value.limit) || Number(value.limit) < 1 || Number(value.limit) > 50)) return false;
  if (value.page !== undefined && (!Number.isInteger(value.page) || Number(value.page) < 1 || Number(value.page) > 1000)) return false;
  if (value.sort !== undefined && !["relevance", "popularity", "latest", "ending", "budget"].includes(String(value.sort))) return false;
  if (value.pricing !== undefined && !["fixed_price", "hourly"].includes(String(value.pricing))) return false;
  if (value.open !== undefined && typeof value.open !== "boolean") return false;
  if (value.location_type !== undefined && !["remote", "onsite"].includes(String(value.location_type))) return false;
  if (value.feature !== undefined && !["urgent", "no_proposals", "prefunded", "featured", "high_value"].includes(String(value.feature))) return false;
  return true;
}

function validateProposalInput(value: unknown): value is ProposalInput {
  if (!isRecord(value) || Object.keys(value).some(key => ![
    "project_id", "description", "amount", "deposit", "currency", "unit", "items", "idempotency_key",
  ].includes(key)) || !Number.isSafeInteger(value.project_id) || Number(value.project_id) < 1 ||
      !cleanText(value.description, 1, 10_000) || !validMoney(value.amount) || value.amount <= 0 ||
      !validMoney(value.deposit) || value.deposit > value.amount ||
      typeof value.currency !== "string" || !CURRENCY_PATTERN.test(value.currency) ||
      !["fixed", "hour"].includes(String(value.unit)) ||
      typeof value.idempotency_key !== "string" || !IDEMPOTENCY_PATTERN.test(value.idempotency_key)) return false;
  if (value.unit === "fixed") {
    if (!Array.isArray(value.items) || value.items.length < 1 || value.items.length > 50) return false;
    let total = 0;
    for (const raw of value.items) {
      if (!isRecord(raw) || Object.keys(raw).some(key => key !== "description" && key !== "cost") ||
          Object.keys(raw).length !== 2 || !cleanText(raw.description, 1, 40) ||
          !validMoney(raw.cost) || raw.cost <= 0) return false;
      total += Number(raw.cost);
    }
    if (Math.round(total * 100) !== Math.round(Number(value.amount) * 100)) return false;
  } else if (value.items !== undefined) return false;
  return true;
}

function validateProposalListInput(value: unknown): value is ProposalListInput {
  if (!isRecord(value) || Object.keys(value).some(key => ![
    "project_id", "status", "limit", "page",
  ].includes(key))) return false;
  if (value.project_id !== undefined &&
      (!Number.isSafeInteger(value.project_id) || Number(value.project_id) < 1)) return false;
  if (value.status !== undefined &&
      !["pending", "accepted", "declined", "cancelled", "processing"].includes(String(value.status))) return false;
  if (value.limit !== undefined &&
      (!Number.isInteger(value.limit) || Number(value.limit) < 1 || Number(value.limit) > 100)) return false;
  if (value.page !== undefined &&
      (!Number.isInteger(value.page) || Number(value.page) < 1 || Number(value.page) > 1000)) return false;
  return true;
}

function validateWorkstreamsInput(value: unknown): value is WorkstreamsInput {
  return isRecord(value) &&
    Object.keys(value).every(key => key === "limit" || key === "page") &&
    (value.limit === undefined || (Number.isInteger(value.limit) && Number(value.limit) >= 1 && Number(value.limit) <= 50)) &&
    (value.page === undefined || (Number.isInteger(value.page) && Number(value.page) >= 1 && Number(value.page) <= 1000));
}

function validateDeliverableInput(value: unknown): value is DeliverableInput {
  return isRecord(value) &&
    Object.keys(value).length === 4 &&
    Number.isSafeInteger(value.workstream_id) && Number(value.workstream_id) > 0 &&
    typeof value.artifact_id === "string" &&
    /^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i.test(value.artifact_id) &&
    cleanText(value.message, 1, 10_000) &&
    typeof value.idempotency_key === "string" && IDEMPOTENCY_PATTERN.test(value.idempotency_key);
}

function validateInvoiceReadInput(value: unknown): value is InvoiceReadInput {
  return isRecord(value) && Object.keys(value).length === 1 &&
    Number.isSafeInteger(value.invoice_id) && Number(value.invoice_id) > 0;
}

function validateEmptyInput(value: unknown): value is Record<string, never> {
  return isRecord(value) && Object.keys(value).length === 0;
}

function validateInvoiceInput(value: unknown): value is InvoiceInput {
  if (!isRecord(value) || Object.keys(value).some(key => ![
    "workstream_id", "message", "items", "idempotency_key",
  ].includes(key)) || !Number.isSafeInteger(value.workstream_id) || Number(value.workstream_id) < 1 ||
      !Array.isArray(value.items) || value.items.length < 1 || value.items.length > 50 ||
      typeof value.idempotency_key !== "string" || !IDEMPOTENCY_PATTERN.test(value.idempotency_key) ||
      (value.message !== undefined && !cleanText(value.message, 1, 5000))) return false;
  for (const raw of value.items) {
    if (!isRecord(raw) ||
        Object.keys(raw).some(key => ![
          "unit", "description", "net_amount", "from_date", "to_date", "hours", "unit_price",
        ].includes(key)) ||
        !cleanText(raw.description, 1, 255) || !validMoney(raw.net_amount) ||
        typeof raw.from_date !== "string" || !/^\d{4}-\d{2}-\d{2}$/.test(raw.from_date) ||
        typeof raw.to_date !== "string" || !/^\d{4}-\d{2}-\d{2}$/.test(raw.to_date) ||
        !["fixed", "hour"].includes(String(raw.unit))) return false;
    const fromDate = new Date(raw.from_date + "T00:00:00Z");
    const toDate = new Date(raw.to_date + "T00:00:00Z");
    if (!Number.isFinite(fromDate.getTime()) || !Number.isFinite(toDate.getTime()) ||
        fromDate.toISOString().slice(0, 10) !== raw.from_date ||
        toDate.toISOString().slice(0, 10) !== raw.to_date ||
        raw.from_date > raw.to_date) return false;
    if (raw.unit === "hour" && (!validMoney(raw.hours) || Number(raw.hours) <= 0 ||
        !validMoney(raw.unit_price) || Number(raw.unit_price) <= 0 ||
        Math.abs(Number(raw.hours) * Number(raw.unit_price) * 100 -
          Math.round(Number(raw.hours) * Number(raw.unit_price) * 100)) >= 1e-8 ||
        Math.round(Number(raw.hours) * Number(raw.unit_price) * 100) !== Math.round(Number(raw.net_amount) * 100))) return false;
    if (raw.unit === "fixed" && (raw.hours !== undefined || raw.unit_price !== undefined)) return false;
    if (value.items[0] && value.items.some(item => item.unit !== value.items[0].unit)) return false;
  }
  return true;
}

function extractPageItems(value: unknown): PphRecord[] {
  if (Array.isArray(value)) return value.filter(isRecord);
  if (!isRecord(value)) return [];
  for (const key of ["items", "results", "records"]) {
    if (Array.isArray(value[key])) return (value[key] as unknown[]).filter(isRecord);
  }
  return [];
}

async function findExistingProjectProposal(
  client: PeoplePerHourClient,
  projectId: number,
  signal?: AbortSignal,
): Promise<PphRecord | null> {
  const result = await client.request("GET", "/me/proposals", {
    signal,
    query: { project_id: projectId, page: 1, limit: 100 },
  });
  const proposals = extractPageItems(result.data);
  return proposals.find(proposal =>
    positiveId(proposal.project_id) === projectId &&
    ["pending", "accepted", "processing"].includes(String(proposal.status))
  ) || null;
}

type FundedWorkstreamContext = {
  workstream: PphRecord;
  project: PphRecord;
};

async function requireFundedWorkstream(
  client: PeoplePerHourClient,
  workstreamId: number,
  signal?: AbortSignal,
): Promise<FundedWorkstreamContext> {
  const workstreamResult = await client.request("GET", "/workstreams/" + workstreamId, { signal });
  const workstream = workstreamResult.data;
  if (!isRecord(workstream) || positiveId(workstream.id) !== workstreamId ||
      workstream.status !== "in_progress") {
    throw new ToolExecutionError("PeoplePerHour WorkStream is not in progress; no work delivery or invoice action can proceed.", false);
  }
  const projectId = positiveId(workstream.project_id);
  if (!projectId) throw new ToolExecutionError("PeoplePerHour WorkStream has no verifiable project ID.", false);
  const projectResult = await client.request("GET", "/projects/" + projectId, { signal });
  const project = projectResult.data;
  if (!isRecord(project) || positiveId(project.id) !== projectId) {
    throw new ToolExecutionError("PeoplePerHour could not verify the parent project for this WorkStream.", false);
  }
  if (project.prefunding_review_pending === true ||
      (project.prefunding_required === true && project.prefunded !== true)) {
    throw new ToolExecutionError("PeoplePerHour funding review is pending or required funding is not confirmed. Do not start or deliver work yet.", false);
  }
  return { workstream, project };
}

async function requireInvoiceableWorkstream(
  client: PeoplePerHourClient,
  workstreamId: number,
  signal?: AbortSignal,
): Promise<FundedWorkstreamContext> {
  const context = await requireFundedWorkstream(client, workstreamId, signal);
  const projectId = positiveId(context.workstream.project_id)!;
  const invoiceableResult = await client.request("GET", "/me/invoice-projects", {
    signal, query: { page: 1, limit: 100 },
  });
  const invoiceable = extractPageItems(invoiceableResult.data)
    .some(item => positiveId(item.project_id) === projectId);
  if (!invoiceable) {
    throw new ToolExecutionError("PeoplePerHour does not list this project as invoiceable for the connected member. Do not raise an invoice until the provider confirms invoiceability.", false);
  }
  return context;
}

function isSafeCsvFilename(value: unknown): value is string {
  return typeof value === "string" &&
    /^[A-Za-z0-9][A-Za-z0-9._-]{0,100}\.csv$/i.test(value);
}

function newPphIdempotencyKey(): string {
  return "jarvis-pph-" + crypto.randomUUID();
}

function ownerApprovalCommand(toolName: string, input: PphRecord): string {
  return "approve tool " + toolName + " " + JSON.stringify(input);
}

function validateProposalPreparationInput(value: unknown): value is ProposalPreparationInput {
  if (!isRecord(value) || Object.hasOwn(value, "idempotency_key")) return false;
  return validateProposalInput({ ...value, idempotency_key: "jarvis-pph-preview-0001" });
}

function validateInvoicePreparationInput(value: unknown): value is InvoicePreparationInput {
  if (!isRecord(value) || Object.hasOwn(value, "idempotency_key")) return false;
  return validateInvoiceInput({ ...value, idempotency_key: "jarvis-pph-preview-0001" });
}

function validateDeliverablePreparationInput(value: unknown): value is DeliverablePreparationInput {
  if (!isRecord(value) || Object.hasOwn(value, "idempotency_key")) return false;
  return validateDeliverableInput({ ...value, idempotency_key: "jarvis-pph-preview-0001" });
}

function positiveId(value: unknown): number | null {
  return Number.isSafeInteger(value) && Number(value) > 0 ? Number(value) : null;
}

function isProjectOpen(value: unknown): value is PphRecord {
  return isRecord(value) && value.open_for_proposals === true &&
    (value.status === undefined || value.status === "open");
}

export function registerPeoplePerHourTools(
  registry: ToolRegistry,
  env: PeoplePerHourEnv,
  fetcher: FetchLike = fetch,
  artifactReader?: (artifactId: string) => Promise<{ filename: string; content: string; contentType: string; expiresAt: string } | null>,
): boolean {
  const client = new PeoplePerHourClient(env, fetcher);
  if (!client.configured) return false;

  registry.register<Record<string, never>, JsonValue>({
    name: "marketplace.peopleperhour.account.status",
    version: "1.0.0",
    description: "Verify the connected PeoplePerHour member identity and API limits. Read-only; never exposes credentials.",
    requiredScopes: [],
    timeoutMs: 12_000,
    idempotent: true,
    maxAttempts: 1,
    validate: (value): value is Record<string, never> => isRecord(value) && Object.keys(value).length === 0,
    execute: async (_input, context) => {
      const [profile, limits, credits] = await Promise.all([
        client.request("GET", "/me", { signal: context.signal }),
        client.request("GET", "/me/limits", { signal: context.signal }),
        client.request("GET", "/me/credits", { signal: context.signal }),
      ]);
      if (!isRecord(profile.data) || !isRecord(credits.data)) {
        throw new ToolExecutionError("PeoplePerHour account or proposal-credit response was malformed.", false);
      }
      return {
        provider: "peopleperhour",
        environment: client.mode,
        connected: true,
        memberId: positiveId(profile.data.id),
        displayName: cleanText(profile.data.name, 1, 160) ? profile.data.name : null,
        currency: typeof profile.data.currency === "string" ? profile.data.currency : null,
        limits: limits.data as JsonValue,
        proposalCredits: Number.isSafeInteger(credits.data.proposal_credits) ? credits.data.proposal_credits : null,
        featuredProposalCredits: Number.isSafeInteger(credits.data.featured_proposal_credits) ? credits.data.featured_proposal_credits : null,
      };
    },
    verify: (_input, output) => isRecord(output) && output.connected === true &&
      output.provider === "peopleperhour" && (output.environment === "live" || output.environment === "sandbox"),
  });

  registry.register<SearchInput, JsonValue>({
    name: "marketplace.peopleperhour.projects.search",
    version: "1.0.0",
    description: "Search published PeoplePerHour projects using the official v3 API. Read-only discovery; project eligibility must be reviewed before proposing.",
    requiredScopes: [],
    timeoutMs: 20_000,
    idempotent: true,
    maxAttempts: 1,
    validate: validateSearchInput,
    execute: async (input, context) => {
      const result = await client.request("GET", "/projects", {
        signal: context.signal,
        query: {
          q: input.q,
          limit: input.limit ?? 20,
          page: input.page ?? 1,
          sort: input.sort,
          pricing: input.pricing,
          open: input.open ?? true,
          location_type: input.location_type,
          feature: input.feature,
        },
      });
      const payload = isRecord(result.data) ? result.data : { items: result.data };
      return {
        provider: "peopleperhour",
        environment: client.mode,
        status: result.status,
        projects: (Array.isArray(payload.items) ? payload.items : Array.isArray(result.data) ? result.data : []) as JsonValue[],
        pagination: (payload.pagination ?? payload.links ?? null) as JsonValue,
        requestId: result.requestId,
      };
    },
    verify: (_input, output) => isRecord(output) && output.provider === "peopleperhour" &&
      Array.isArray(output.projects),
  });

  registry.register<WorkstreamsInput, JsonValue>({
    name: "marketplace.peopleperhour.projects.recommended",
    version: "1.0.0",
    description: "Read PeoplePerHour's account-specific recommended projects matched to the connected seller profile and skills. Read-only opportunity discovery.",
    requiredScopes: [],
    timeoutMs: 20_000,
    idempotent: true,
    maxAttempts: 1,
    validate: validateWorkstreamsInput,
    execute: async (input, context) => {
      const result = await client.request("GET", "/me/recommended-projects", {
        signal: context.signal,
        query: { page: input.page ?? 1, limit: input.limit ?? 20 },
      });
      return {
        provider: "peopleperhour",
        environment: client.mode,
        projects: extractPageItems(result.data) as JsonValue[],
        pagination: (isRecord(result.data) ? result.data.links ?? null : null) as JsonValue,
        requestId: result.requestId,
      };
    },
    verify: (_input, output) => isRecord(output) && output.provider === "peopleperhour" &&
      Array.isArray(output.projects),
  });

  registry.register<{ project_id: number }, JsonValue>({
    name: "marketplace.peopleperhour.projects.read",
    version: "1.0.0",
    description: "Read a published PeoplePerHour project and its current open-for-proposals, budget, currency and scope fields.",
    requiredScopes: [],
    timeoutMs: 12_000,
    idempotent: true,
    maxAttempts: 1,
    validate: (value): value is { project_id: number } =>
      isRecord(value) && Number.isSafeInteger(value.project_id) && Number(value.project_id) > 0 &&
      Object.keys(value).every(key => key === "project_id"),
    execute: async (input, context) => {
      const result = await client.request("GET", "/projects/" + input.project_id, { signal: context.signal });
      if (!isRecord(result.data)) throw new ToolExecutionError("PeoplePerHour project response was malformed.", false);
      return { provider: "peopleperhour", environment: client.mode, project: result.data as JsonValue, requestId: result.requestId };
    },
    verify: (_input, output) => isRecord(output) && output.provider === "peopleperhour" && isRecord(output.project),
  });

  registry.register<ProposalPreparationInput, JsonValue>({
    name: "marketplace.peopleperhour.proposals.prepare",
    version: "1.0.0",
    description: "Prepare, but never submit, an exact PeoplePerHour proposal input. Re-checks the live project and returns the Android owner-approval command with a new stable idempotency key.",
    requiredScopes: [],
    timeoutMs: 15_000,
    idempotent: false,
    maxAttempts: 1,
    validate: validateProposalPreparationInput,
    execute: async (input, context) => {
      const projectResult = await client.request("GET", "/projects/" + input.project_id, { signal: context.signal });
      const project = projectResult.data;
      if (!isProjectOpen(project)) throw new ToolExecutionError("PeoplePerHour project is no longer open for proposals; no approval command was prepared.", false);
      if (String(project.currency || "").toUpperCase() !== input.currency) {
        throw new ToolExecutionError("Proposal currency does not match the current project currency.", false);
      }
      const projectUnit = project.pricing === "hourly" ? "hour" :
        project.pricing === "fixed_price" ? "fixed" : null;
      if (!projectUnit || projectUnit !== input.unit) throw new ToolExecutionError("Proposal unit does not match the current project pricing.", false);
      if (input.unit === "fixed" && validMoney(project.budget) && input.amount > Number(project.budget)) {
        throw new ToolExecutionError("Proposal amount exceeds the published fixed-price budget.", false);
      }
      if (project.prefunding_review_pending === true ||
          (project.prefunding_required === true && project.prefunded !== true)) {
        throw new ToolExecutionError("The project requires prefunding or is awaiting a funding review. Do not prepare a proposal until the funding state is understood.", false);
      }
      const existingProposal = await findExistingProjectProposal(client, input.project_id, context.signal);
      if (existingProposal) {
        throw new ToolExecutionError(
          "This account already has a " + String(existingProposal.status) +
          " proposal (ID " + String(existingProposal.id ?? "unknown") +
          ") for this project. Reconcile the existing proposal; do not submit another.",
          false,
        );
      }
      const [creditResult, commissionResult] = await Promise.all([
        client.request("GET", "/me/credits", { signal: context.signal }),
        client.request("POST", "/commission-estimates", {
          body: { project_id: input.project_id, amount: input.amount, with_vat: true },
          signal: context.signal,
        }),
      ]);
      if (!isRecord(creditResult.data) || !Number.isSafeInteger(creditResult.data.proposal_credits) ||
          Number(creditResult.data.proposal_credits) < 1) {
        throw new ToolExecutionError("The PeoplePerHour account has no confirmed proposal credits. No approval command was prepared and no proposal was sent.", false);
      }
      const approvedInput: ProposalInput = { ...input, idempotency_key: newPphIdempotencyKey() };
      const tool = "marketplace.peopleperhour.proposals.submit";
      return {
        provider: "peopleperhour",
        environment: client.mode,
        status: "ready_for_owner_review",
        project: {
          id: input.project_id,
          title: typeof project.title === "string" ? project.title : null,
          status: project.status,
          open_for_proposals: project.open_for_proposals,
          currency: project.currency,
          pricing: project.pricing,
          budget: project.budget ?? null,
        },
        proposedAmount: input.amount,
        deposit: input.deposit,
        currency: input.currency,
        unit: input.unit,
        availableProposalCredits: creditResult.data.proposal_credits,
        commissionEstimate: commissionResult.data as JsonValue,
        idempotencyKey: approvedInput.idempotency_key,
        externalActionPerformed: false,
        approvalCommand: ownerApprovalCommand(tool, approvedInput as unknown as PphRecord),
        nextStep: "Review the entire exact input and command. Send the command to JARVIS only when ready for the Android biometric approval dialog.",
      };
    },
    verify: (_input, output) => isRecord(output) && output.provider === "peopleperhour" &&
      output.status === "ready_for_owner_review" && output.externalActionPerformed === false &&
      typeof output.approvalCommand === "string" && output.approvalCommand.startsWith("approve tool marketplace.peopleperhour.proposals.submit "),
  });

  registry.register<ProposalInput, JsonValue>({
    name: "marketplace.peopleperhour.proposals.submit",
    version: "1.0.0",
    description: "Submit one owner-reviewed proposal to an open PeoplePerHour project. Requires exact Android biometric approval; checks project status/currency/unit, sends a platform idempotency key, and re-reads the created proposal before confirming.",
    requiredScopes: ["owner:approval"],
    timeoutMs: 35_000,
    idempotent: false,
    maxAttempts: 1,
    validate: validateProposalInput,
    execute: async (input, context) => {
      const projectResult = await client.request("GET", "/projects/" + input.project_id, { signal: context.signal });
      const project = projectResult.data;
      if (!isProjectOpen(project)) {
        throw new ToolExecutionError("PeoplePerHour project is no longer open for proposals; nothing was submitted.", false);
      }
      if (String(project.currency || "").toUpperCase() !== input.currency) {
        throw new ToolExecutionError("Proposal currency does not match the current project currency; nothing was submitted.", false);
      }
      const projectUnit = project.pricing === "hourly" ? "hour" :
        project.pricing === "fixed_price" ? "fixed" : null;
      if (!projectUnit || projectUnit !== input.unit) {
        throw new ToolExecutionError("Proposal unit does not match the current project pricing; nothing was submitted.", false);
      }
      if (input.unit === "fixed" && validMoney(project.budget) && input.amount > Number(project.budget)) {
        throw new ToolExecutionError("Proposal amount exceeds the published project budget; nothing was submitted.", false);
      }
      if (project.prefunding_review_pending === true ||
          (project.prefunding_required === true && project.prefunded !== true)) {
        throw new ToolExecutionError("The project requires prefunding or is awaiting a funding review; proposal submission is blocked.", false);
      }
      const existingProposal = await findExistingProjectProposal(client, input.project_id, context.signal);
      if (existingProposal) {
        throw new ToolExecutionError(
          "This account already has a " + String(existingProposal.status) +
          " proposal (ID " + String(existingProposal.id ?? "unknown") +
          ") for this project. Reconcile the existing proposal; no duplicate was submitted.",
          false,
        );
      }
      const credits = await client.request("GET", "/me/credits", { signal: context.signal });
      if (!isRecord(credits.data) || !Number.isSafeInteger(credits.data.proposal_credits) ||
          Number(credits.data.proposal_credits) < 1) {
        throw new ToolExecutionError("PeoplePerHour reports no remaining proposal credits; no proposal was submitted.", false);
      }
      const body: PphRecord = {
        description: input.description,
        amount: input.amount,
        deposit: input.deposit,
        unit: input.unit,
      };
      if (input.items) body.items = input.items;
      const submitted = await client.request("POST", "/projects/" + input.project_id + "/proposals", {
        body,
        idempotencyKey: input.idempotency_key,
        signal: context.signal,
      });
      if (!isRecord(submitted.data)) {
        throw new ToolExecutionError("PeoplePerHour accepted the proposal request but returned no proposal record. Reconcile the project before retrying.", false);
      }
      const proposalId = positiveId(submitted.data.id);
      if (!proposalId) throw new ToolExecutionError("PeoplePerHour proposal submission outcome is not yet verifiable. Reconcile the project before retrying.", false);
      const confirmed = await client.request("GET", "/proposals/" + proposalId, { signal: context.signal });
      const proposal = confirmed.data;
      if (!isRecord(proposal) || positiveId(proposal.id) !== proposalId ||
          positiveId(proposal.project_id) !== input.project_id ||
          proposal.description !== input.description ||
          Number(proposal.amount) !== input.amount ||
          String(proposal.currency || "").toUpperCase() !== input.currency ||
          proposal.unit !== input.unit) {
        throw new ToolExecutionError("PeoplePerHour proposal was created but its exact postcondition could not be verified. Do not submit again until the account is reconciled.", false);
      }
      return {
        provider: "peopleperhour",
        environment: client.mode,
        submitted: true,
        proposalId,
        projectId: input.project_id,
        amount: input.amount,
        currency: input.currency,
        unit: input.unit,
        status: typeof proposal.status === "string" ? proposal.status : "unknown",
        idempotencyKey: input.idempotency_key,
        requestId: confirmed.requestId || submitted.requestId,
      };
    },
    verify: (input, output) => isRecord(output) && output.provider === "peopleperhour" &&
      output.submitted === true && positiveId(output.proposalId) !== null &&
      output.projectId === input.project_id && output.amount === input.amount &&
      output.currency === input.currency && output.unit === input.unit &&
      output.idempotencyKey === input.idempotency_key,
  });

  registry.register<ProposalListInput, JsonValue>({
    name: "marketplace.peopleperhour.proposals.list",
    version: "1.0.0",
    description: "Read proposals submitted by the connected PeoplePerHour member, optionally filtered by project and status. Use to reconcile pending/accepted proposals and avoid duplicate submissions.",
    requiredScopes: [],
    timeoutMs: 15_000,
    idempotent: true,
    maxAttempts: 1,
    validate: validateProposalListInput,
    execute: async (input, context) => {
      const result = await client.request("GET", "/me/proposals", {
        signal: context.signal,
        query: {
          project_id: input.project_id,
          status: input.status,
          page: input.page ?? 1,
          limit: input.limit ?? 20,
        },
      });
      const payload = isRecord(result.data) ? result.data : { items: result.data };
      return {
        provider: "peopleperhour",
        environment: client.mode,
        proposals: (Array.isArray(payload.items) ? payload.items :
          Array.isArray(result.data) ? result.data : []) as JsonValue[],
        pagination: (payload.pagination ?? payload.links ?? null) as JsonValue,
        requestId: result.requestId,
      };
    },
    verify: (_input, output) => isRecord(output) && output.provider === "peopleperhour" &&
      Array.isArray(output.proposals),
  });

  registry.register<{ limit?: number; page?: number }, JsonValue>({
    name: "marketplace.peopleperhour.workstreams.list",
    version: "1.0.0",
    description: "List the connected member's PeoplePerHour WorkStreams; read-only.",
    requiredScopes: [],
    timeoutMs: 15_000,
    idempotent: true,
    maxAttempts: 1,
    validate: validateWorkstreamsInput,
    execute: async (input, context) => {
      const result = await client.request("GET", "/workstreams", {
        signal: context.signal,
        query: { limit: input.limit ?? 20, page: input.page ?? 1 },
      });
      return { provider: "peopleperhour", environment: client.mode, workstreams: result.data as JsonValue, requestId: result.requestId };
    },
    verify: (_input, output) => isRecord(output) && output.provider === "peopleperhour" &&
      (Array.isArray(output.workstreams) || isRecord(output.workstreams)),
  });

  registry.register<WorkstreamReadInput, JsonValue>({
    name: "marketplace.peopleperhour.workstreams.read",
    version: "1.0.0",
    description: "Read an awarded PeoplePerHour WorkStream, its current project funding requirements and whether it appears in the member's invoiceable-project list. Use before accepting work, delivery or invoice preparation.",
    requiredScopes: [],
    timeoutMs: 20_000,
    idempotent: true,
    maxAttempts: 1,
    validate: value => isRecord(value) && Object.keys(value).length === 1 &&
      Number.isSafeInteger(value.workstream_id) && Number(value.workstream_id) > 0,
    execute: async (input, context) => {
      const workstreamResult = await client.request("GET", "/workstreams/" + input.workstream_id, { signal: context.signal });
      const workstream = workstreamResult.data;
      if (!isRecord(workstream) || positiveId(workstream.id) !== input.workstream_id) {
        throw new ToolExecutionError("PeoplePerHour did not return the requested WorkStream.", false);
      }
      const projectId = positiveId(workstream.project_id);
      if (!projectId) throw new ToolExecutionError("PeoplePerHour WorkStream has no verifiable project ID.", false);
      const [projectResult, invoiceableResult] = await Promise.all([
        client.request("GET", "/projects/" + projectId, { signal: context.signal }),
        client.request("GET", "/me/invoice-projects", { signal: context.signal, query: { page: 1, limit: 100 } }),
      ]);
      const project = projectResult.data;
      if (!isRecord(project) || positiveId(project.id) !== projectId) {
        throw new ToolExecutionError("PeoplePerHour parent project response was malformed.", false);
      }
      const invoiceable = extractPageItems(invoiceableResult.data)
        .some(item => positiveId(item.project_id) === projectId);
      const prefundingRequired = project.prefunding_required === true;
      const prefunded = project.prefunded === true;
      return {
        provider: "peopleperhour",
        environment: client.mode,
        workstream,
        project: {
          id: projectId,
          title: typeof project.title === "string" ? project.title : null,
          status: project.status,
          prefundingRequired,
          prefunded,
          prefundingReviewPending: project.prefunding_review_pending === true,
          currency: typeof project.currency === "string" ? project.currency : null,
        },
        invoiceable,
        safeToStartOrDeliver: workstream.status === "in_progress" &&
          !project.prefunding_review_pending &&
          (!prefundingRequired || prefunded),
        safeToInvoice: invoiceable,
        requestId: projectResult.requestId || workstreamResult.requestId,
      };
    },
    verify: (_input, output) => isRecord(output) && output.provider === "peopleperhour" &&
      isRecord(output.workstream) && isRecord(output.project) &&
      typeof output.invoiceable === "boolean" && typeof output.safeToStartOrDeliver === "boolean",
  });

  if (artifactReader) {
    registry.register<DeliverablePreparationInput, JsonValue>({
      name: "marketplace.peopleperhour.deliverables.prepare",
      version: "1.0.0",
      description: "Prepare, but never send, a verified JARVIS CSV artifact to an active PeoplePerHour WorkStream. Returns an exact Android owner-approval command.",
      requiredScopes: [],
      timeoutMs: 20_000,
      idempotent: false,
      maxAttempts: 1,
      validate: validateDeliverablePreparationInput,
      execute: async (input, context) => {
        const [workstreamContext, artifact] = await Promise.all([
          import { ToolExecutionError, type JsonValue, type ToolRegistry } from "./tool_registry.ts";

export interface PeoplePerHourEnv {
  PPH_API_KEY?: string;
  PPH_SANDBOX_ENABLED?: string;
}

type PphRecord = Record<string, unknown>;
type PphResult = { status: number; data: unknown; requestId: string | null };
type FetchLike = typeof fetch;

const LIVE_ORIGIN = "https://www.peopleperhour.com/v3";
const SANDBOX_ORIGIN = "https://www.peopleperhour.com/v3/sandbox";
const IDEMPOTENCY_PATTERN = /^[A-Za-z0-9._-]{8,128}$/;
const CURRENCY_PATTERN = /^[A-Z]{3}$/;

function isRecord(value: unknown): value is PphRecord {
  return Boolean(value && typeof value === "object" && !Array.isArray(value));
}

function cleanText(value: unknown, min: number, max: number): value is string {
  return typeof value === "string" && value.trim().length >= min &&
    value.trim().length <= max && !/[\u0000-\u0008\u000b\u000c\u000e-\u001f]/.test(value);
}

function validMoney(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value) &&
    value >= 0 && Math.abs(value * 100 - Math.round(value * 100)) < 1e-8;
}

function getData(payload: unknown): unknown {
  if (!isRecord(payload) || !Object.hasOwn(payload, "data")) return payload;
  return payload.data;
}

function getRequestId(headers: Headers): string | null {
  return headers.get("X-Request-Id") || headers.get("Request-Id") || null;
}

function toSafeProviderError(status: number, payload: unknown, retryAfter: string | null): ToolExecutionError {
  const record = isRecord(payload) ? payload : {};
  const firstFieldError = Array.isArray(record.errors)
    ? record.errors.find(item => isRecord(item) && cleanText(item.detail, 1, 180))
    : null;
  const title = cleanText(record.title, 1, 160) ? record.title :
    cleanText(record.error, 1, 160) ? record.error :
    isRecord(firstFieldError) && cleanText(firstFieldError.detail, 1, 180)
      ? firstFieldError.detail : "PeoplePerHour API request failed.";
  const requestId = cleanText(record.request_id, 1, 128) ? " Request ID: " + record.request_id : "";
  const retry = status === 429 && retryAfter ? " Retry after " + retryAfter + " seconds." : "";
  return new ToolExecutionError(title.slice(0, 180) + requestId + retry, false);
}

export class PeoplePerHourClient {
  private readonly apiKey: string | undefined;
  private readonly sandboxEnabled: boolean;
  private readonly fetcher: FetchLike;
  private sandboxToken: string | null = null;
  private sandboxTokenExpiresAt = 0;

  constructor(env: PeoplePerHourEnv, fetcher: FetchLike = fetch) {
    this.apiKey = env.PPH_API_KEY?.trim() || undefined;
    this.sandboxEnabled = env.PPH_SANDBOX_ENABLED === "true";
    this.fetcher = fetcher;
  }

  get configured(): boolean {
    return Boolean(this.apiKey || this.sandboxEnabled);
  }

  get mode(): "live" | "sandbox" | "not_configured" {
    return this.apiKey ? "live" : this.sandboxEnabled ? "sandbox" : "not_configured";
  }

  private async getBearerToken(signal?: AbortSignal): Promise<string> {
    if (this.apiKey) return this.apiKey;
    if (!this.sandboxEnabled) {
      throw new ToolExecutionError("PeoplePerHour is not connected. Add PPH_API_KEY as a Worker secret or explicitly enable sandbox mode.", false);
    }
    if (this.sandboxToken && Date.now() < this.sandboxTokenExpiresAt) return this.sandboxToken;
    const response = await this.fetcher(SANDBOX_ORIGIN + "/credentials", {
      method: "POST",
      headers: { "Accept": "application/json" },
      signal,
    });
    const text = await response.text();
    let body: unknown = null;
    try { body = text ? JSON.parse(text) : null; } catch { /* handled below */ }
    const data = getData(body);
    if (!response.ok || !isRecord(data) || !cleanText(data.token, 8, 4096)) {
      throw toSafeProviderError(response.status, body, response.headers.get("Retry-After"));
    }
    this.sandboxToken = data.token;
    this.sandboxTokenExpiresAt = Date.now() + 8 * 60 * 1000;
    return data.token;
  }

  async uploadMessageFile(
    filename: string,
    content: string,
    signal?: AbortSignal,
  ): Promise<{ uploadId: string; filename: string }> {
    if (!/^[A-Za-z0-9][A-Za-z0-9._-]{0,100}\.csv$/i.test(filename)) {
      throw new ToolExecutionError("PeoplePerHour delivery filename is invalid.", false);
    }
    const bytes = new TextEncoder().encode(content);
    if (bytes.byteLength < 1 || bytes.byteLength > 50_000) {
      throw new ToolExecutionError("Only non-empty CSV deliverables up to 50 KB can be uploaded by this workflow.", false);
    }
    const token = await this.getBearerToken(signal);
    const origin = this.apiKey ? LIVE_ORIGIN : SANDBOX_ORIGIN;
    const ownedFileBuffer = new ArrayBuffer(bytes.byteLength);
    new Uint8Array(ownedFileBuffer).set(bytes);
    const form = new FormData();
    form.set("purpose", "message");
    form.set("file", new Blob([ownedFileBuffer], { type: "text/csv" }), filename);
    let response: Response;
    try {
      response = await this.fetcher(origin + "/uploads", {
        method: "POST",
        headers: { "Accept": "application/json", "Authorization": "Bearer " + token },
        body: form,
        ...(signal ? { signal } : {}),
        redirect: "error",
      });
    } catch {
      throw new ToolExecutionError("PeoplePerHour upload outcome is unknown. Check the WorkStream/account before creating another upload.", false);
    }
    const text = await response.text();
    if (text.length > 64 * 1024) throw new ToolExecutionError("PeoplePerHour upload response exceeded its size limit.", false);
    let payload: unknown = null;
    try { payload = text ? JSON.parse(text) : null; } catch {
      throw new ToolExecutionError("PeoplePerHour upload returned a non-JSON response.", false);
    }
    if (!response.ok) throw toSafeProviderError(response.status, payload, response.headers.get("Retry-After"));
    const data = getData(payload);
    const uploadId = isRecord(data)
      ? (cleanText(data.id, 8, 128) ? data.id :
        cleanText(data.upload_id, 8, 128) ? data.upload_id : null)
      : null;
    const confirmedFilename = isRecord(data) && data.name !== undefined ? data.name : filename;
    if (!uploadId || !isRecord(data) ||
        (data.purpose !== undefined && data.purpose !== "message") ||
        !isSafeCsvFilename(confirmedFilename)) {
      const keys = isRecord(data) ? Object.keys(data).sort().join(",") : "non-object";
      const purpose = isRecord(data) && typeof data.purpose === "string" ? data.purpose : "not-returned";
      throw new ToolExecutionError(
        "PeoplePerHour upload response could not be safely confirmed (fields: " + keys +
        "; purpose: " + purpose + "). No WorkStream message was sent.",
        false,
      );
    }
    return { uploadId, filename: confirmedFilename };
  }

  async request(
    method: "GET" | "POST",
    path: string,
    options: { query?: Record<string, string | number | boolean | undefined>; body?: PphRecord; idempotencyKey?: string; signal?: AbortSignal } = {},
  ): Promise<PphResult> {
    if (!/^\/[a-z0-9_./-]{1,180}$/i.test(path) || path.includes("..")) {
      throw new ToolExecutionError("PeoplePerHour request path is invalid.", false);
    }
    if (options.idempotencyKey && !IDEMPOTENCY_PATTERN.test(options.idempotencyKey)) {
      throw new ToolExecutionError("PeoplePerHour idempotency key is invalid.", false);
    }
    const token = await this.getBearerToken(options.signal);
    const origin = this.apiKey ? LIVE_ORIGIN : SANDBOX_ORIGIN;
    const url = new URL(origin + path);
    for (const [key, value] of Object.entries(options.query || {})) {
      if (value !== undefined) url.searchParams.set(key, String(value));
    }
    if (url.origin !== "https://www.peopleperhour.com" || !url.pathname.startsWith("/v3/")) {
      throw new ToolExecutionError("PeoplePerHour API destination failed its origin check.", false);
    }
    const headers = new Headers({
      "Accept": "application/json",
      "Authorization": "Bearer " + token,
    });
    if (options.body) headers.set("Content-Type", "application/json; charset=utf-8");
    if (options.idempotencyKey) headers.set("Idempotency-Key", options.idempotencyKey);
    let response: Response;
    try {
      response = await this.fetcher(url.toString(), {
        method,
        headers,
        ...(options.body ? { body: JSON.stringify(options.body) } : {}),
        ...(options.signal ? { signal: options.signal } : {}),
        redirect: "error",
      });
    } catch (error) {
      if (options.signal?.aborted) throw new ToolExecutionError("PeoplePerHour request was cancelled.", false);
      throw new ToolExecutionError("PeoplePerHour network outcome is unknown. Reconcile the resource before retrying; do not create a new idempotency key.", false);
    }
    const text = response.status === 204 ? "" : await response.text();
    if (text.length > 1_048_576) throw new ToolExecutionError("PeoplePerHour response exceeded the 1 MiB limit.", false);
    let payload: unknown = null;
    try { payload = text ? JSON.parse(text) : null; } catch {
      throw new ToolExecutionError("PeoplePerHour returned a non-JSON response.", false);
    }
    if (!response.ok) {
      throw toSafeProviderError(response.status, payload, response.headers.get("Retry-After"));
    }
    return { status: response.status, data: getData(payload), requestId: getRequestId(response.headers) };
  }
}

type SearchInput = {
  q: string;
  limit?: number;
  page?: number;
  sort?: "relevance" | "popularity" | "latest" | "ending" | "budget";
  pricing?: "fixed_price" | "hourly";
  open?: boolean;
  location_type?: "remote" | "onsite";
  feature?: "urgent" | "no_proposals" | "prefunded" | "featured" | "high_value";
};

type ProposalListInput = {
  project_id?: number;
  status?: "pending" | "accepted" | "declined" | "cancelled" | "processing";
  limit?: number;
  page?: number;
};
type WorkstreamsInput = { limit?: number; page?: number };
type WorkstreamReadInput = { workstream_id: number };
type InvoiceReadInput = { invoice_id: number };
type DeliverableInput = {
  workstream_id: number;
  artifact_id: string;
  message: string;
  idempotency_key: string;
};
type InvoiceItemInput = {
  unit: "fixed" | "hour";
  description: string;
  net_amount: number;
  from_date: string;
  to_date: string;
  hours?: number;
  unit_price?: number;
};
type InvoiceInput = {
  workstream_id: number;
  message?: string;
  items: InvoiceItemInput[];
  idempotency_key: string;
};
type ProposalPreparationInput = Omit<ProposalInput, "idempotency_key">;
type InvoicePreparationInput = Omit<InvoiceInput, "idempotency_key">;
type DeliverablePreparationInput = Omit<DeliverableInput, "idempotency_key">;
type ProposalItem = { description: string; cost: number };
type ProposalInput = {
  project_id: number;
  description: string;
  amount: number;
  deposit: number;
  currency: string;
  unit: "fixed" | "hour";
  items?: ProposalItem[];
  idempotency_key: string;
};

function validateSearchInput(value: unknown): value is SearchInput {
  if (!isRecord(value) || Object.keys(value).some(key => ![
    "q", "limit", "page", "sort", "pricing", "open", "location_type", "feature",
  ].includes(key)) || !cleanText(value.q, 1, 160)) return false;
  if (value.limit !== undefined && (!Number.isInteger(value.limit) || Number(value.limit) < 1 || Number(value.limit) > 50)) return false;
  if (value.page !== undefined && (!Number.isInteger(value.page) || Number(value.page) < 1 || Number(value.page) > 1000)) return false;
  if (value.sort !== undefined && !["relevance", "popularity", "latest", "ending", "budget"].includes(String(value.sort))) return false;
  if (value.pricing !== undefined && !["fixed_price", "hourly"].includes(String(value.pricing))) return false;
  if (value.open !== undefined && typeof value.open !== "boolean") return false;
  if (value.location_type !== undefined && !["remote", "onsite"].includes(String(value.location_type))) return false;
  if (value.feature !== undefined && !["urgent", "no_proposals", "prefunded", "featured", "high_value"].includes(String(value.feature))) return false;
  return true;
}

function validateProposalInput(value: unknown): value is ProposalInput {
  if (!isRecord(value) || Object.keys(value).some(key => ![
    "project_id", "description", "amount", "deposit", "currency", "unit", "items", "idempotency_key",
  ].includes(key)) || !Number.isSafeInteger(value.project_id) || Number(value.project_id) < 1 ||
      !cleanText(value.description, 1, 10_000) || !validMoney(value.amount) || value.amount <= 0 ||
      !validMoney(value.deposit) || value.deposit > value.amount ||
      typeof value.currency !== "string" || !CURRENCY_PATTERN.test(value.currency) ||
      !["fixed", "hour"].includes(String(value.unit)) ||
      typeof value.idempotency_key !== "string" || !IDEMPOTENCY_PATTERN.test(value.idempotency_key)) return false;
  if (value.unit === "fixed") {
    if (!Array.isArray(value.items) || value.items.length < 1 || value.items.length > 50) return false;
    let total = 0;
    for (const raw of value.items) {
      if (!isRecord(raw) || Object.keys(raw).some(key => key !== "description" && key !== "cost") ||
          Object.keys(raw).length !== 2 || !cleanText(raw.description, 1, 40) ||
          !validMoney(raw.cost) || raw.cost <= 0) return false;
      total += Number(raw.cost);
    }
    if (Math.round(total * 100) !== Math.round(Number(value.amount) * 100)) return false;
  } else if (value.items !== undefined) return false;
  return true;
}

function validateProposalListInput(value: unknown): value is ProposalListInput {
  if (!isRecord(value) || Object.keys(value).some(key => ![
    "project_id", "status", "limit", "page",
  ].includes(key))) return false;
  if (value.project_id !== undefined &&
      (!Number.isSafeInteger(value.project_id) || Number(value.project_id) < 1)) return false;
  if (value.status !== undefined &&
      !["pending", "accepted", "declined", "cancelled", "processing"].includes(String(value.status))) return false;
  if (value.limit !== undefined &&
      (!Number.isInteger(value.limit) || Number(value.limit) < 1 || Number(value.limit) > 100)) return false;
  if (value.page !== undefined &&
      (!Number.isInteger(value.page) || Number(value.page) < 1 || Number(value.page) > 1000)) return false;
  return true;
}

function validateWorkstreamsInput(value: unknown): value is WorkstreamsInput {
  return isRecord(value) &&
    Object.keys(value).every(key => key === "limit" || key === "page") &&
    (value.limit === undefined || (Number.isInteger(value.limit) && Number(value.limit) >= 1 && Number(value.limit) <= 50)) &&
    (value.page === undefined || (Number.isInteger(value.page) && Number(value.page) >= 1 && Number(value.page) <= 1000));
}

function validateDeliverableInput(value: unknown): value is DeliverableInput {
  return isRecord(value) &&
    Object.keys(value).length === 4 &&
    Number.isSafeInteger(value.workstream_id) && Number(value.workstream_id) > 0 &&
    typeof value.artifact_id === "string" &&
    /^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i.test(value.artifact_id) &&
    cleanText(value.message, 1, 10_000) &&
    typeof value.idempotency_key === "string" && IDEMPOTENCY_PATTERN.test(value.idempotency_key);
}

function validateInvoiceReadInput(value: unknown): value is InvoiceReadInput {
  return isRecord(value) && Object.keys(value).length === 1 &&
    Number.isSafeInteger(value.invoice_id) && Number(value.invoice_id) > 0;
}

function validateEmptyInput(value: unknown): value is Record<string, never> {
  return isRecord(value) && Object.keys(value).length === 0;
}

function validateInvoiceInput(value: unknown): value is InvoiceInput {
  if (!isRecord(value) || Object.keys(value).some(key => ![
    "workstream_id", "message", "items", "idempotency_key",
  ].includes(key)) || !Number.isSafeInteger(value.workstream_id) || Number(value.workstream_id) < 1 ||
      !Array.isArray(value.items) || value.items.length < 1 || value.items.length > 50 ||
      typeof value.idempotency_key !== "string" || !IDEMPOTENCY_PATTERN.test(value.idempotency_key) ||
      (value.message !== undefined && !cleanText(value.message, 1, 5000))) return false;
  for (const raw of value.items) {
    if (!isRecord(raw) ||
        Object.keys(raw).some(key => ![
          "unit", "description", "net_amount", "from_date", "to_date", "hours", "unit_price",
        ].includes(key)) ||
        !cleanText(raw.description, 1, 255) || !validMoney(raw.net_amount) ||
        typeof raw.from_date !== "string" || !/^\d{4}-\d{2}-\d{2}$/.test(raw.from_date) ||
        typeof raw.to_date !== "string" || !/^\d{4}-\d{2}-\d{2}$/.test(raw.to_date) ||
        !["fixed", "hour"].includes(String(raw.unit))) return false;
    const fromDate = new Date(raw.from_date + "T00:00:00Z");
    const toDate = new Date(raw.to_date + "T00:00:00Z");
    if (!Number.isFinite(fromDate.getTime()) || !Number.isFinite(toDate.getTime()) ||
        fromDate.toISOString().slice(0, 10) !== raw.from_date ||
        toDate.toISOString().slice(0, 10) !== raw.to_date ||
        raw.from_date > raw.to_date) return false;
    if (raw.unit === "hour" && (!validMoney(raw.hours) || Number(raw.hours) <= 0 ||
        !validMoney(raw.unit_price) || Number(raw.unit_price) <= 0 ||
        Math.abs(Number(raw.hours) * Number(raw.unit_price) * 100 -
          Math.round(Number(raw.hours) * Number(raw.unit_price) * 100)) >= 1e-8 ||
        Math.round(Number(raw.hours) * Number(raw.unit_price) * 100) !== Math.round(Number(raw.net_amount) * 100))) return false;
    if (raw.unit === "fixed" && (raw.hours !== undefined || raw.unit_price !== undefined)) return false;
    if (value.items[0] && value.items.some(item => item.unit !== value.items[0].unit)) return false;
  }
  return true;
}

function extractPageItems(value: unknown): PphRecord[] {
  if (Array.isArray(value)) return value.filter(isRecord);
  if (!isRecord(value)) return [];
  for (const key of ["items", "results", "records"]) {
    if (Array.isArray(value[key])) return (value[key] as unknown[]).filter(isRecord);
  }
  return [];
}

async function findExistingProjectProposal(
  client: PeoplePerHourClient,
  projectId: number,
  signal?: AbortSignal,
): Promise<PphRecord | null> {
  const result = await client.request("GET", "/me/proposals", {
    signal,
    query: { project_id: projectId, page: 1, limit: 100 },
  });
  const proposals = extractPageItems(result.data);
  return proposals.find(proposal =>
    positiveId(proposal.project_id) === projectId &&
    ["pending", "accepted", "processing"].includes(String(proposal.status))
  ) || null;
}

type FundedWorkstreamContext = {
  workstream: PphRecord;
  project: PphRecord;
};

async function requireFundedWorkstream(
  client: PeoplePerHourClient,
  workstreamId: number,
  signal?: AbortSignal,
): Promise<FundedWorkstreamContext> {
  const workstreamResult = await client.request("GET", "/workstreams/" + workstreamId, { signal });
  const workstream = workstreamResult.data;
  if (!isRecord(workstream) || positiveId(workstream.id) !== workstreamId ||
      workstream.status !== "in_progress") {
    throw new ToolExecutionError("PeoplePerHour WorkStream is not in progress; no work delivery or invoice action can proceed.", false);
  }
  const projectId = positiveId(workstream.project_id);
  if (!projectId) throw new ToolExecutionError("PeoplePerHour WorkStream has no verifiable project ID.", false);
  const projectResult = await client.request("GET", "/projects/" + projectId, { signal });
  const project = projectResult.data;
  if (!isRecord(project) || positiveId(project.id) !== projectId) {
    throw new ToolExecutionError("PeoplePerHour could not verify the parent project for this WorkStream.", false);
  }
  if (project.prefunding_review_pending === true ||
      (project.prefunding_required === true && project.prefunded !== true)) {
    throw new ToolExecutionError("PeoplePerHour funding review is pending or required funding is not confirmed. Do not start or deliver work yet.", false);
  }
  return { workstream, project };
}

async function requireInvoiceableWorkstream(
  client: PeoplePerHourClient,
  workstreamId: number,
  signal?: AbortSignal,
): Promise<FundedWorkstreamContext> {
  const context = await requireFundedWorkstream(client, workstreamId, signal);
  const projectId = positiveId(context.workstream.project_id)!;
  const invoiceableResult = await client.request("GET", "/me/invoice-projects", {
    signal, query: { page: 1, limit: 100 },
  });
  const invoiceable = extractPageItems(invoiceableResult.data)
    .some(item => positiveId(item.project_id) === projectId);
  if (!invoiceable) {
    throw new ToolExecutionError("PeoplePerHour does not list this project as invoiceable for the connected member. Do not raise an invoice until the provider confirms invoiceability.", false);
  }
  return context;
}

function isSafeCsvFilename(value: unknown): value is string {
  return typeof value === "string" &&
    /^[A-Za-z0-9][A-Za-z0-9._-]{0,100}\.csv$/i.test(value);
}

function newPphIdempotencyKey(): string {
  return "jarvis-pph-" + crypto.randomUUID();
}

function ownerApprovalCommand(toolName: string, input: PphRecord): string {
  return "approve tool " + toolName + " " + JSON.stringify(input);
}

function validateProposalPreparationInput(value: unknown): value is ProposalPreparationInput {
  if (!isRecord(value) || Object.hasOwn(value, "idempotency_key")) return false;
  return validateProposalInput({ ...value, idempotency_key: "jarvis-pph-preview-0001" });
}

function validateInvoicePreparationInput(value: unknown): value is InvoicePreparationInput {
  if (!isRecord(value) || Object.hasOwn(value, "idempotency_key")) return false;
  return validateInvoiceInput({ ...value, idempotency_key: "jarvis-pph-preview-0001" });
}

function validateDeliverablePreparationInput(value: unknown): value is DeliverablePreparationInput {
  if (!isRecord(value) || Object.hasOwn(value, "idempotency_key")) return false;
  return validateDeliverableInput({ ...value, idempotency_key: "jarvis-pph-preview-0001" });
}

function positiveId(value: unknown): number | null {
  return Number.isSafeInteger(value) && Number(value) > 0 ? Number(value) : null;
}

function isProjectOpen(value: unknown): value is PphRecord {
  return isRecord(value) && value.open_for_proposals === true &&
    (value.status === undefined || value.status === "open");
}

export function registerPeoplePerHourTools(
  registry: ToolRegistry,
  env: PeoplePerHourEnv,
  fetcher: FetchLike = fetch,
  artifactReader?: (artifactId: string) => Promise<{ filename: string; content: string; contentType: string; expiresAt: string } | null>,
): boolean {
  const client = new PeoplePerHourClient(env, fetcher);
  if (!client.configured) return false;

  registry.register<Record<string, never>, JsonValue>({
    name: "marketplace.peopleperhour.account.status",
    version: "1.0.0",
    description: "Verify the connected PeoplePerHour member identity and API limits. Read-only; never exposes credentials.",
    requiredScopes: [],
    timeoutMs: 12_000,
    idempotent: true,
    maxAttempts: 1,
    validate: (value): value is Record<string, never> => isRecord(value) && Object.keys(value).length === 0,
    execute: async (_input, context) => {
      const [profile, limits, credits] = await Promise.all([
        client.request("GET", "/me", { signal: context.signal }),
        client.request("GET", "/me/limits", { signal: context.signal }),
        client.request("GET", "/me/credits", { signal: context.signal }),
      ]);
      if (!isRecord(profile.data) || !isRecord(credits.data)) {
        throw new ToolExecutionError("PeoplePerHour account or proposal-credit response was malformed.", false);
      }
      return {
        provider: "peopleperhour",
        environment: client.mode,
        connected: true,
        memberId: positiveId(profile.data.id),
        displayName: cleanText(profile.data.name, 1, 160) ? profile.data.name : null,
        currency: typeof profile.data.currency === "string" ? profile.data.currency : null,
        limits: limits.data as JsonValue,
        proposalCredits: Number.isSafeInteger(credits.data.proposal_credits) ? credits.data.proposal_credits : null,
        featuredProposalCredits: Number.isSafeInteger(credits.data.featured_proposal_credits) ? credits.data.featured_proposal_credits : null,
      };
    },
    verify: (_input, output) => isRecord(output) && output.connected === true &&
      output.provider === "peopleperhour" && (output.environment === "live" || output.environment === "sandbox"),
  });

  registry.register<SearchInput, JsonValue>({
    name: "marketplace.peopleperhour.projects.search",
    version: "1.0.0",
    description: "Search published PeoplePerHour projects using the official v3 API. Read-only discovery; project eligibility must be reviewed before proposing.",
    requiredScopes: [],
    timeoutMs: 20_000,
    idempotent: true,
    maxAttempts: 1,
    validate: validateSearchInput,
    execute: async (input, context) => {
      const result = await client.request("GET", "/projects", {
        signal: context.signal,
        query: {
          q: input.q,
          limit: input.limit ?? 20,
          page: input.page ?? 1,
          sort: input.sort,
          pricing: input.pricing,
          open: input.open ?? true,
          location_type: input.location_type,
          feature: input.feature,
        },
      });
      const payload = isRecord(result.data) ? result.data : { items: result.data };
      return {
        provider: "peopleperhour",
        environment: client.mode,
        status: result.status,
        projects: (Array.isArray(payload.items) ? payload.items : Array.isArray(result.data) ? result.data : []) as JsonValue[],
        pagination: (payload.pagination ?? payload.links ?? null) as JsonValue,
        requestId: result.requestId,
      };
    },
    verify: (_input, output) => isRecord(output) && output.provider === "peopleperhour" &&
      Array.isArray(output.projects),
  });

  registry.register<WorkstreamsInput, JsonValue>({
    name: "marketplace.peopleperhour.projects.recommended",
    version: "1.0.0",
    description: "Read PeoplePerHour's account-specific recommended projects matched to the connected seller profile and skills. Read-only opportunity discovery.",
    requiredScopes: [],
    timeoutMs: 20_000,
    idempotent: true,
    maxAttempts: 1,
    validate: validateWorkstreamsInput,
    execute: async (input, context) => {
      const result = await client.request("GET", "/me/recommended-projects", {
        signal: context.signal,
        query: { page: input.page ?? 1, limit: input.limit ?? 20 },
      });
      return {
        provider: "peopleperhour",
        environment: client.mode,
        projects: extractPageItems(result.data) as JsonValue[],
        pagination: (isRecord(result.data) ? result.data.links ?? null : null) as JsonValue,
        requestId: result.requestId,
      };
    },
    verify: (_input, output) => isRecord(output) && output.provider === "peopleperhour" &&
      Array.isArray(output.projects),
  });

  registry.register<{ project_id: number }, JsonValue>({
    name: "marketplace.peopleperhour.projects.read",
    version: "1.0.0",
    description: "Read a published PeoplePerHour project and its current open-for-proposals, budget, currency and scope fields.",
    requiredScopes: [],
    timeoutMs: 12_000,
    idempotent: true,
    maxAttempts: 1,
    validate: (value): value is { project_id: number } =>
      isRecord(value) && Number.isSafeInteger(value.project_id) && Number(value.project_id) > 0 &&
      Object.keys(value).every(key => key === "project_id"),
    execute: async (input, context) => {
      const result = await client.request("GET", "/projects/" + input.project_id, { signal: context.signal });
      if (!isRecord(result.data)) throw new ToolExecutionError("PeoplePerHour project response was malformed.", false);
      return { provider: "peopleperhour", environment: client.mode, project: result.data as JsonValue, requestId: result.requestId };
    },
    verify: (_input, output) => isRecord(output) && output.provider === "peopleperhour" && isRecord(output.project),
  });

  registry.register<ProposalPreparationInput, JsonValue>({
    name: "marketplace.peopleperhour.proposals.prepare",
    version: "1.0.0",
    description: "Prepare, but never submit, an exact PeoplePerHour proposal input. Re-checks the live project and returns the Android owner-approval command with a new stable idempotency key.",
    requiredScopes: [],
    timeoutMs: 15_000,
    idempotent: false,
    maxAttempts: 1,
    validate: validateProposalPreparationInput,
    execute: async (input, context) => {
      const projectResult = await client.request("GET", "/projects/" + input.project_id, { signal: context.signal });
      const project = projectResult.data;
      if (!isProjectOpen(project)) throw new ToolExecutionError("PeoplePerHour project is no longer open for proposals; no approval command was prepared.", false);
      if (String(project.currency || "").toUpperCase() !== input.currency) {
        throw new ToolExecutionError("Proposal currency does not match the current project currency.", false);
      }
      const projectUnit = project.pricing === "hourly" ? "hour" :
        project.pricing === "fixed_price" ? "fixed" : null;
      if (!projectUnit || projectUnit !== input.unit) throw new ToolExecutionError("Proposal unit does not match the current project pricing.", false);
      if (input.unit === "fixed" && validMoney(project.budget) && input.amount > Number(project.budget)) {
        throw new ToolExecutionError("Proposal amount exceeds the published fixed-price budget.", false);
      }
      if (project.prefunding_review_pending === true ||
          (project.prefunding_required === true && project.prefunded !== true)) {
        throw new ToolExecutionError("The project requires prefunding or is awaiting a funding review. Do not prepare a proposal until the funding state is understood.", false);
      }
      const existingProposal = await findExistingProjectProposal(client, input.project_id, context.signal);
      if (existingProposal) {
        throw new ToolExecutionError(
          "This account already has a " + String(existingProposal.status) +
          " proposal (ID " + String(existingProposal.id ?? "unknown") +
          ") for this project. Reconcile the existing proposal; do not submit another.",
          false,
        );
      }
      const [creditResult, commissionResult] = await Promise.all([
        client.request("GET", "/me/credits", { signal: context.signal }),
        client.request("POST", "/commission-estimates", {
          body: { project_id: input.project_id, amount: input.amount, with_vat: true },
          signal: context.signal,
        }),
      ]);
      if (!isRecord(creditResult.data) || !Number.isSafeInteger(creditResult.data.proposal_credits) ||
          Number(creditResult.data.proposal_credits) < 1) {
        throw new ToolExecutionError("The PeoplePerHour account has no confirmed proposal credits. No approval command was prepared and no proposal was sent.", false);
      }
      const approvedInput: ProposalInput = { ...input, idempotency_key: newPphIdempotencyKey() };
      const tool = "marketplace.peopleperhour.proposals.submit";
      return {
        provider: "peopleperhour",
        environment: client.mode,
        status: "ready_for_owner_review",
        project: {
          id: input.project_id,
          title: typeof project.title === "string" ? project.title : null,
          status: project.status,
          open_for_proposals: project.open_for_proposals,
          currency: project.currency,
          pricing: project.pricing,
          budget: project.budget ?? null,
        },
        proposedAmount: input.amount,
        deposit: input.deposit,
        currency: input.currency,
        unit: input.unit,
        availableProposalCredits: creditResult.data.proposal_credits,
        commissionEstimate: commissionResult.data as JsonValue,
        idempotencyKey: approvedInput.idempotency_key,
        externalActionPerformed: false,
        approvalCommand: ownerApprovalCommand(tool, approvedInput as unknown as PphRecord),
        nextStep: "Review the entire exact input and command. Send the command to JARVIS only when ready for the Android biometric approval dialog.",
      };
    },
    verify: (_input, output) => isRecord(output) && output.provider === "peopleperhour" &&
      output.status === "ready_for_owner_review" && output.externalActionPerformed === false &&
      typeof output.approvalCommand === "string" && output.approvalCommand.startsWith("approve tool marketplace.peopleperhour.proposals.submit "),
  });

  registry.register<ProposalInput, JsonValue>({
    name: "marketplace.peopleperhour.proposals.submit",
    version: "1.0.0",
    description: "Submit one owner-reviewed proposal to an open PeoplePerHour project. Requires exact Android biometric approval; checks project status/currency/unit, sends a platform idempotency key, and re-reads the created proposal before confirming.",
    requiredScopes: ["owner:approval"],
    timeoutMs: 35_000,
    idempotent: false,
    maxAttempts: 1,
    validate: validateProposalInput,
    execute: async (input, context) => {
      const projectResult = await client.request("GET", "/projects/" + input.project_id, { signal: context.signal });
      const project = projectResult.data;
      if (!isProjectOpen(project)) {
        throw new ToolExecutionError("PeoplePerHour project is no longer open for proposals; nothing was submitted.", false);
      }
      if (String(project.currency || "").toUpperCase() !== input.currency) {
        throw new ToolExecutionError("Proposal currency does not match the current project currency; nothing was submitted.", false);
      }
      const projectUnit = project.pricing === "hourly" ? "hour" :
        project.pricing === "fixed_price" ? "fixed" : null;
      if (!projectUnit || projectUnit !== input.unit) {
        throw new ToolExecutionError("Proposal unit does not match the current project pricing; nothing was submitted.", false);
      }
      if (input.unit === "fixed" && validMoney(project.budget) && input.amount > Number(project.budget)) {
        throw new ToolExecutionError("Proposal amount exceeds the published project budget; nothing was submitted.", false);
      }
      if (project.prefunding_review_pending === true ||
          (project.prefunding_required === true && project.prefunded !== true)) {
        throw new ToolExecutionError("The project requires prefunding or is awaiting a funding review; proposal submission is blocked.", false);
      }
      const existingProposal = await findExistingProjectProposal(client, input.project_id, context.signal);
      if (existingProposal) {
        throw new ToolExecutionError(
          "This account already has a " + String(existingProposal.status) +
          " proposal (ID " + String(existingProposal.id ?? "unknown") +
          ") for this project. Reconcile the existing proposal; no duplicate was submitted.",
          false,
        );
      }
      const credits = await client.request("GET", "/me/credits", { signal: context.signal });
      if (!isRecord(credits.data) || !Number.isSafeInteger(credits.data.proposal_credits) ||
          Number(credits.data.proposal_credits) < 1) {
        throw new ToolExecutionError("PeoplePerHour reports no remaining proposal credits; no proposal was submitted.", false);
      }
      const body: PphRecord = {
        description: input.description,
        amount: input.amount,
        deposit: input.deposit,
        unit: input.unit,
      };
      if (input.items) body.items = input.items;
      const submitted = await client.request("POST", "/projects/" + input.project_id + "/proposals", {
        body,
        idempotencyKey: input.idempotency_key,
        signal: context.signal,
      });
      if (!isRecord(submitted.data)) {
        throw new ToolExecutionError("PeoplePerHour accepted the proposal request but returned no proposal record. Reconcile the project before retrying.", false);
      }
      const proposalId = positiveId(submitted.data.id);
      if (!proposalId) throw new ToolExecutionError("PeoplePerHour proposal submission outcome is not yet verifiable. Reconcile the project before retrying.", false);
      const confirmed = await client.request("GET", "/proposals/" + proposalId, { signal: context.signal });
      const proposal = confirmed.data;
      if (!isRecord(proposal) || positiveId(proposal.id) !== proposalId ||
          positiveId(proposal.project_id) !== input.project_id ||
          proposal.description !== input.description ||
          Number(proposal.amount) !== input.amount ||
          String(proposal.currency || "").toUpperCase() !== input.currency ||
          proposal.unit !== input.unit) {
        throw new ToolExecutionError("PeoplePerHour proposal was created but its exact postcondition could not be verified. Do not submit again until the account is reconciled.", false);
      }
      return {
        provider: "peopleperhour",
        environment: client.mode,
        submitted: true,
        proposalId,
        projectId: input.project_id,
        amount: input.amount,
        currency: input.currency,
        unit: input.unit,
        status: typeof proposal.status === "string" ? proposal.status : "unknown",
        idempotencyKey: input.idempotency_key,
        requestId: confirmed.requestId || submitted.requestId,
      };
    },
    verify: (input, output) => isRecord(output) && output.provider === "peopleperhour" &&
      output.submitted === true && positiveId(output.proposalId) !== null &&
      output.projectId === input.project_id && output.amount === input.amount &&
      output.currency === input.currency && output.unit === input.unit &&
      output.idempotencyKey === input.idempotency_key,
  });

  registry.register<ProposalListInput, JsonValue>({
    name: "marketplace.peopleperhour.proposals.list",
    version: "1.0.0",
    description: "Read proposals submitted by the connected PeoplePerHour member, optionally filtered by project and status. Use to reconcile pending/accepted proposals and avoid duplicate submissions.",
    requiredScopes: [],
    timeoutMs: 15_000,
    idempotent: true,
    maxAttempts: 1,
    validate: validateProposalListInput,
    execute: async (input, context) => {
      const result = await client.request("GET", "/me/proposals", {
        signal: context.signal,
        query: {
          project_id: input.project_id,
          status: input.status,
          page: input.page ?? 1,
          limit: input.limit ?? 20,
        },
      });
      const payload = isRecord(result.data) ? result.data : { items: result.data };
      return {
        provider: "peopleperhour",
        environment: client.mode,
        proposals: (Array.isArray(payload.items) ? payload.items :
          Array.isArray(result.data) ? result.data : []) as JsonValue[],
        pagination: (payload.pagination ?? payload.links ?? null) as JsonValue,
        requestId: result.requestId,
      };
    },
    verify: (_input, output) => isRecord(output) && output.provider === "peopleperhour" &&
      Array.isArray(output.proposals),
  });

  registry.register<{ limit?: number; page?: number }, JsonValue>({
    name: "marketplace.peopleperhour.workstreams.list",
    version: "1.0.0",
    description: "List the connected member's PeoplePerHour WorkStreams; read-only.",
    requiredScopes: [],
    timeoutMs: 15_000,
    idempotent: true,
    maxAttempts: 1,
    validate: validateWorkstreamsInput,
    execute: async (input, context) => {
      const result = await client.request("GET", "/workstreams", {
        signal: context.signal,
        query: { limit: input.limit ?? 20, page: input.page ?? 1 },
      });
      return { provider: "peopleperhour", environment: client.mode, workstreams: result.data as JsonValue, requestId: result.requestId };
    },
    verify: (_input, output) => isRecord(output) && output.provider === "peopleperhour" &&
      (Array.isArray(output.workstreams) || isRecord(output.workstreams)),
  });

  registry.register<WorkstreamReadInput, JsonValue>({
    name: "marketplace.peopleperhour.workstreams.read",
    version: "1.0.0",
    description: "Read an awarded PeoplePerHour WorkStream, its current project funding requirements and whether it appears in the member's invoiceable-project list. Use before accepting work, delivery or invoice preparation.",
    requiredScopes: [],
    timeoutMs: 20_000,
    idempotent: true,
    maxAttempts: 1,
    validate: value => isRecord(value) && Object.keys(value).length === 1 &&
      Number.isSafeInteger(value.workstream_id) && Number(value.workstream_id) > 0,
    execute: async (input, context) => {
      const workstreamResult = await client.request("GET", "/workstreams/" + input.workstream_id, { signal: context.signal });
      const workstream = workstreamResult.data;
      if (!isRecord(workstream) || positiveId(workstream.id) !== input.workstream_id) {
        throw new ToolExecutionError("PeoplePerHour did not return the requested WorkStream.", false);
      }
      const projectId = positiveId(workstream.project_id);
      if (!projectId) throw new ToolExecutionError("PeoplePerHour WorkStream has no verifiable project ID.", false);
      const [projectResult, invoiceableResult] = await Promise.all([
        client.request("GET", "/projects/" + projectId, { signal: context.signal }),
        client.request("GET", "/me/invoice-projects", { signal: context.signal, query: { page: 1, limit: 100 } }),
      ]);
      const project = projectResult.data;
      if (!isRecord(project) || positiveId(project.id) !== projectId) {
        throw new ToolExecutionError("PeoplePerHour parent project response was malformed.", false);
      }
      const invoiceable = extractPageItems(invoiceableResult.data)
        .some(item => positiveId(item.project_id) === projectId);
      const prefundingRequired = project.prefunding_required === true;
      const prefunded = project.prefunded === true;
      return {
        provider: "peopleperhour",
        environment: client.mode,
        workstream,
        project: {
          id: projectId,
          title: typeof project.title === "string" ? project.title : null,
          status: project.status,
          prefundingRequired,
          prefunded,
          prefundingReviewPending: project.prefunding_review_pending === true,
          currency: typeof project.currency === "string" ? project.currency : null,
        },
        invoiceable,
        safeToStartOrDeliver: workstream.status === "in_progress" &&
          !project.prefunding_review_pending &&
          (!prefundingRequired || prefunded) && invoiceable,
        requestId: projectResult.requestId || workstreamResult.requestId,
      };
    },
    verify: (_input, output) => isRecord(output) && output.provider === "peopleperhour" &&
      isRecord(output.workstream) && isRecord(output.project) &&
      typeof output.invoiceable === "boolean" && typeof output.safeToStartOrDeliver === "boolean",
  });

  if (artifactReader) {
    registry.register<DeliverablePreparationInput, JsonValue>({
      name: "marketplace.peopleperhour.deliverables.prepare",
      version: "1.0.0",
      description: "Prepare, but never send, a verified JARVIS CSV artifact to an active PeoplePerHour WorkStream. Returns an exact Android owner-approval command.",
      requiredScopes: [],
      timeoutMs: 20_000,
      idempotent: false,
      maxAttempts: 1,
      validate: validateDeliverablePreparationInput,
      execute: async (input, context) => {
        const [workstreamContext, artifact] = await Promise.all([
          requireFundedWorkstream(client, input.workstream_id, context.signal),
          artifactReader(input.artifact_id),
        ]);
        const { workstream, project } = workstreamContext;
        if (!artifact || artifact.contentType !== "text/csv; charset=utf-8" ||
            !isSafeCsvFilename(artifact.filename) ||
            !Number.isFinite(Date.parse(artifact.expiresAt)) || Date.parse(artifact.expiresAt) <= Date.now()) {
          throw new ToolExecutionError("The JARVIS CSV artifact is missing, expired or failed integrity validation.", false);
        }
        const approvedInput: DeliverableInput = { ...input, idempotency_key: newPphIdempotencyKey() };
        const tool = "marketplace.peopleperhour.deliverables.submit";
        return {
          provider: "peopleperhour",
          environment: client.mode,
          status: "ready_for_owner_review",
          workstream: {
            id: input.workstream_id,
            projectId: positiveId(workstream.project_id),
            title: typeof workstream.title === "string" ? workstream.title : null,
            status: workstream.status,
            prefundingRequired: project.prefunding_required === true,
            prefunded: project.prefunded === true,
            prefundingReviewPending: project.prefunding_review_pending === true,
          },
          artifact: {
            id: input.artifact_id,
            filename: artifact.filename,
            bytes: new TextEncoder().encode(artifact.content).byteLength,
            expiresAt: artifact.expiresAt,
          },
          idempotencyKey: approvedInput.idempotency_key,
          externalActionPerformed: false,
          approvalCommand: ownerApprovalCommand(tool, approvedInput as unknown as PphRecord),
          nextStep: "Review the exact message and attached CSV. Send the command only when ready for Android biometric approval.",
        };
      },
      verify: (_input, output) => isRecord(output) && output.provider === "peopleperhour" &&
        output.status === "ready_for_owner_review" && output.externalActionPerformed === false &&
        typeof output.approvalCommand === "string" && output.approvalCommand.startsWith("approve tool marketplace.peopleperhour.deliverables.submit "),
    });

    registry.register<DeliverableInput, JsonValue>({
      name: "marketplace.peopleperhour.deliverables.submit",
      version: "1.0.0",
      description: "Deliver a verified JARVIS CSV artifact to an active PeoplePerHour WorkStream. Requires exact Android biometric owner approval, stages the file as a message attachment, sends one idempotent WorkStream message, and re-reads the message/attachment before confirming.",
      requiredScopes: ["owner:approval"],
      timeoutMs: 45_000,
      idempotent: false,
      maxAttempts: 1,
      validate: validateDeliverableInput,
      execute: async (input, context) => {
        const [workstreamContext, artifact] = await Promise.all([
          ,
          artifactReader(input.artifact_id),
        ]);
        const { workstream, project } = workstreamContext;
        if (!artifact || artifact.contentType !== "text/csv; charset=utf-8" ||
            !isSafeCsvFilename(artifact.filename) ||
            !Number.isFinite(Date.parse(artifact.expiresAt)) ||
            Date.parse(artifact.expiresAt) <= Date.now()) {
          throw new ToolExecutionError("The requested JARVIS CSV artifact is missing, expired or failed integrity validation.", false);
        }
        const staged = await client.uploadMessageFile(artifact.filename, artifact.content, context.signal);
        const sent = await client.request("POST", "/workstreams/" + input.workstream_id + "/messages", {
          body: { text: input.message, upload_ids: [staged.uploadId] },
          idempotencyKey: input.idempotency_key,
          signal: context.signal,
        });
        if (!isRecord(sent.data) || !positiveId(sent.data.id)) {
          throw new ToolExecutionError("The attachment was staged but PPH did not confirm a message ID. Reconcile this WorkStream before retrying.", false);
        }
        const messageId = positiveId(sent.data.id)!;
        // The documented API exposes messages as a WorkStream collection, not
        // through a standalone GET /messages/{id} endpoint.
        const messagePage = await client.request("GET", "/workstreams/" + input.workstream_id + "/messages", {
          query: { limit: 100 },
          signal: context.signal,
        });
        const message = extractPageItems(messagePage.data)
          .find(item => positiveId(item.id) === messageId);
        const attachments = message && Array.isArray(message.attachments) ? message.attachments : [];
        const attachmentConfirmed = attachments.some(raw => {
          if (!isRecord(raw)) return false;
          const name = raw.name ?? raw.filename ?? raw.file_name;
          return name === artifact.filename || raw.id === staged.uploadId;
        });
        if (!message || positiveId(message.id) !== messageId ||
            positiveId(message.workstream_id) !== input.workstream_id ||
            message.text !== input.message || !attachmentConfirmed) {
          throw new ToolExecutionError("The delivery message exists but its exact attachment/content postcondition could not be verified. Reconcile the WorkStream before retrying.", false);
        }
        return {
          provider: "peopleperhour",
          environment: client.mode,
          delivered: true,
          workstreamId: input.workstream_id,
          messageId,
          filename: artifact.filename,
          artifactId: input.artifact_id,
          attachmentCount: attachments.length,
          idempotencyKey: input.idempotency_key,
          requestId: messagePage.requestId || sent.requestId,
        };
      },
      verify: (input, output) => isRecord(output) && output.provider === "peopleperhour" &&
        output.delivered === true && output.workstreamId === input.workstream_id &&
        positiveId(output.messageId) !== null && output.artifactId === input.artifact_id &&
        typeof output.filename === "string" && output.idempotencyKey === input.idempotency_key,
    });
  }

  registry.register<{ invoice_id: number }, JsonValue>({
    name: "marketplace.peopleperhour.invoices.read",
    version: "1.0.0",
    description: "Read a PeoplePerHour invoice, including status, amount, paid and released timestamps; does not initiate payment or withdrawal.",
    requiredScopes: [],
    timeoutMs: 12_000,
    idempotent: true,
    maxAttempts: 1,
    validate: validateInvoiceReadInput,
    execute: async (input, context) => {
      const result = await client.request("GET", "/invoices/" + input.invoice_id, { signal: context.signal });
      if (!isRecord(result.data)) throw new ToolExecutionError("PeoplePerHour invoice response was malformed.", false);
      return { provider: "peopleperhour", environment: client.mode, invoice: result.data as JsonValue, requestId: result.requestId };
    },
    verify: (_input, output) => isRecord(output) && output.provider === "peopleperhour" && isRecord(output.invoice),
  });

  registry.register<Record<string, never>, JsonValue>({
    name: "marketplace.peopleperhour.earnings.read",
    version: "1.0.0",
    description: "Read PeoplePerHour invoice totals, earned amounts and available platform balances. Does not verify a Pakistani withdrawal destination or initiate a withdrawal.",
    requiredScopes: [],
    timeoutMs: 18_000,
    idempotent: true,
    maxAttempts: 1,
    validate: validateEmptyInput,
    execute: async (_input, context) => {
      const [statistics, balances] = await Promise.all([
        client.request("GET", "/me/invoice-statistics", { signal: context.signal }),
        client.request("GET", "/me/balances", { signal: context.signal }),
      ]);
      return {
        provider: "peopleperhour",
        environment: client.mode,
        invoiceStatistics: statistics.data as JsonValue,
        availableBalances: balances.data as JsonValue,
        payoutDestinationVerified: false,
        withdrawalsEnabled: false,
      };
    },
    verify: (_input, output) => isRecord(output) && output.provider === "peopleperhour" &&
      isRecord(output.invoiceStatistics) && Object.hasOwn(output, "availableBalances") &&
      output.payoutDestinationVerified === false && output.withdrawalsEnabled === false,
  });

  registry.register<InvoicePreparationInput, JsonValue>({
    name: "marketplace.peopleperhour.invoices.prepare",
    version: "1.0.0",
    description: "Prepare, but never raise, an invoice for completed PeoplePerHour WorkStream work. Checks active WorkStream status and returns a new exact owner-approval command.",
    requiredScopes: [],
    timeoutMs: 15_000,
    idempotent: false,
    maxAttempts: 1,
    validate: validateInvoicePreparationInput,
    execute: async (input, context) => {
      const { workstream, project } = await requireInvoiceableWorkstream(client, input.workstream_id, context.signal);
      const approvedInput: InvoiceInput = { ...input, idempotency_key: newPphIdempotencyKey() };
      const tool = "marketplace.peopleperhour.invoices.create";
      return {
        provider: "peopleperhour",
        environment: client.mode,
        status: "ready_for_owner_review",
        workstream: {
          id: input.workstream_id,
          projectId: positiveId(workstream.project_id),
          title: typeof workstream.title === "string" ? workstream.title : null,
          status: workstream.status,
          prefundingRequired: project.prefunding_required === true,
          prefunded: project.prefunded === true,
          prefundingReviewPending: project.prefunding_review_pending === true,
          invoiceable: true,
        },
        expectedNetAmount: Math.round(input.items.reduce((sum, item) => sum + item.net_amount, 0) * 100) / 100,
        currency: typeof workstream.currency === "string" ? workstream.currency : null,
        idempotencyKey: approvedInput.idempotency_key,
        externalActionPerformed: false,
        approvalCommand: ownerApprovalCommand(tool, approvedInput as unknown as PphRecord),
        nextStep: "Confirm the work is complete and the line items are accurate. Send the exact command only when ready for Android biometric approval.",
      };
    },
    verify: (_input, output) => isRecord(output) && output.provider === "peopleperhour" &&
      output.status === "ready_for_owner_review" && output.externalActionPerformed === false &&
      typeof output.approvalCommand === "string" && output.approvalCommand.startsWith("approve tool marketplace.peopleperhour.invoices.create "),
  });

  registry.register<InvoiceInput, JsonValue>({
    name: "marketplace.peopleperhour.invoices.create",
    version: "1.0.0",
    description: "Raise one owner-approved PeoplePerHour invoice for completed WorkStream work. Requires Android biometric approval and a platform idempotency key; re-reads the invoice before confirmation.",
    requiredScopes: ["owner:approval"],
    timeoutMs: 35_000,
    idempotent: false,
    maxAttempts: 1,
    validate: validateInvoiceInput,
    execute: async (input, context) => {
      const { workstream, project } = await requireInvoiceableWorkstream(client, input.workstream_id, context.signal);
      const body: PphRecord = { items: input.items };
      if (input.message) body.message = input.message;
      const created = await client.request("POST", "/workstreams/" + input.workstream_id + "/invoices", {
        body,
        idempotencyKey: input.idempotency_key,
        signal: context.signal,
      });
      if (!isRecord(created.data) || !positiveId(created.data.id)) {
        throw new ToolExecutionError("PeoplePerHour accepted the invoice request but returned no invoice ID. Reconcile the WorkStream before retrying.", false);
      }
      const invoiceId = positiveId(created.data.id)!;
      const confirmed = await client.request("GET", "/invoices/" + invoiceId, { signal: context.signal });
      const invoice = confirmed.data;
      const expectedAmount = Math.round(input.items.reduce((sum, item) => sum + item.net_amount, 0) * 100) / 100;
      const actualItems = isRecord(invoice) && Array.isArray(invoice.items) ? invoice.items : [];
      const exactItems = actualItems.length === input.items.length && input.items.every((expected, index) => {
        const actual = actualItems[index];
        return isRecord(actual) &&
          actual.description === expected.description &&
          actual.unit === expected.unit &&
          Number(actual.net_amount) === expected.net_amount &&
          actual.from_date === expected.from_date &&
          actual.to_date === expected.to_date &&
          (expected.unit !== "hour" ||
            (Number(actual.hours) === expected.hours && Number(actual.unit_price) === expected.unit_price));
      });
      if (!isRecord(invoice) || positiveId(invoice.id) !== invoiceId ||
          positiveId(invoice.project_id) !== positiveId(workstream.project_id) ||
          Number(invoice.amount) !== expectedAmount || !exactItems) {
        throw new ToolExecutionError("PeoplePerHour invoice was created but its exact line items, project and amount could not be verified. Reconcile before retrying.", false);
      }
      return {
        provider: "peopleperhour",
        environment: client.mode,
        raised: true,
        invoiceId,
        workstreamId: input.workstream_id,
        amount: Number(invoice.amount),
        currency: typeof invoice.currency === "string" ? invoice.currency : null,
        status: typeof invoice.status === "string" ? invoice.status : "unknown",
        paidAt: typeof invoice.paid_at === "string" ? invoice.paid_at : null,
        releasedAt: typeof invoice.released_at === "string" ? invoice.released_at : null,
        idempotencyKey: input.idempotency_key,
        requestId: confirmed.requestId || created.requestId,
      };
    },
    verify: (input, output) => isRecord(output) && output.provider === "peopleperhour" &&
      output.raised === true && positiveId(output.invoiceId) !== null &&
      output.workstreamId === input.workstream_id &&
      output.amount === Math.round(input.items.reduce((sum, item) => sum + item.net_amount, 0) * 100) / 100 &&
      output.idempotencyKey === input.idempotency_key,
  });

  return true;
}
