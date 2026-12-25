import { isPublicEgressAddress } from "./official_page_network_policy.ts";

const MAX_SOURCE_BYTES = 1024 * 1024;
const MAX_DNS_RESPONSE_BYTES = 32 * 1024;
const MAX_TITLE_LENGTH = 240;
const MAX_TEXT_LENGTH = 1800;
const MAX_REDIRECTS = 3;
const REDIRECT_STATUSES = new Set([301, 302, 303, 307, 308]);
const ALLOWED_MEDIA_TYPES = new Set(["text/html", "application/xhtml+xml", "text/plain"]);
const RESERVED_SUFFIXES = [
  "localhost", "local", "localdomain", "internal", "intranet", "test",
  "invalid", "example", "onion", "home.arpa", "arpa", "alt", "corp",
  "lan", "home", "private",
];

type WorkerDnsResolver = {
  resolve4(hostname: string): Promise<string[]>;
  resolve6(hostname: string): Promise<string[]>;
};

type FetchDependencies = {
  resolver?: WorkerDnsResolver;
  fetcher?: typeof fetch;
  dnsFetcher?: typeof fetch;
  timeoutMs?: number;
};

type DnsJsonAnswer = {
  type?: number;
  data?: string;
};

type DnsJsonResponse = {
  Status?: number;
  TC?: boolean;
  Answer?: DnsJsonAnswer[];
};

async function readLimitedText(response: Response, maxBytes: number): Promise<string> {
  const declared = response.headers.get("content-length");
  if (declared !== null) {
    const size = Number(declared);
    if (!Number.isSafeInteger(size) || size < 0 || size > maxBytes) {
      throw new Error("DNS response exceeded its byte limit.");
    }
  }
  if (!response.body) return "";
  const reader = response.body.getReader();
  const chunks: Uint8Array[] = [];
  let total = 0;
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      total += value.byteLength;
      if (total > maxBytes) {
        await reader.cancel();
        throw new Error("DNS response exceeded its byte limit.");
      }
      chunks.push(value);
    }
  } finally {
    reader.releaseLock();
  }
  const bytes = new Uint8Array(total);
  let offset = 0;
  for (const chunk of chunks) {
    bytes.set(chunk, offset);
    offset += chunk.byteLength;
  }
  return new TextDecoder("utf-8").decode(bytes);
}

async function queryCloudflareDns(
  hostname: string,
  recordType: "A" | "AAAA",
  signal: AbortSignal,
  fetcher: typeof fetch,
): Promise<string[]> {
  const endpoint = new URL("https://cloudflare-dns.com/dns-query");
  endpoint.searchParams.set("name", hostname);
  endpoint.searchParams.set("type", recordType);
  const timeoutController = new AbortController();
  const abortFromParent = () => timeoutController.abort(
    signal.reason || new Error("Official-page DNS lookup was cancelled."),
  );
  if (signal.aborted) abortFromParent();
  else signal.addEventListener("abort", abortFromParent, { once: true });
  const timeout = setTimeout(
    () => timeoutController.abort(new Error("Official-page DNS lookup timed out.")),
    4_000,
  );
  try {
    const response = await fetcher(endpoint.href, {
      method: "GET",
      // Manual mode is supported on the gateway's current compatibility date; redirects are rejected below.
      redirect: "manual",
      cache: "no-store",
      signal: timeoutController.signal,
      headers: { "Accept": "application/dns-json" },
    });
    if (!response.ok ||
        !String(response.headers.get("content-type") || "").toLowerCase().includes("application/dns-json")) {
      await response.body?.cancel();
      throw new Error("Cloudflare DNS-over-HTTPS lookup failed.");
    }
    const raw = await readLimitedText(response, MAX_DNS_RESPONSE_BYTES);
    let data: DnsJsonResponse;
    try {
      data = JSON.parse(raw) as DnsJsonResponse;
    } catch {
      throw new Error("Cloudflare DNS-over-HTTPS returned malformed JSON.");
    }
    if (data.Status !== 0) {
      throw new Error("Cloudflare DNS-over-HTTPS returned a DNS error.");
    }
    if (data.TC === true) {
      throw new Error("Cloudflare DNS-over-HTTPS returned a truncated DNS answer set.");
    }
    if (data.TC !== undefined && typeof data.TC !== "boolean") {
      throw new Error("Cloudflare DNS-over-HTTPS returned malformed truncation metadata.");
    }
    if (data.Answer === undefined) return [];
    if (!Array.isArray(data.Answer)) {
      throw new Error("Cloudflare DNS-over-HTTPS returned a malformed answer set.");
    }
    const expectedType = recordType === "A" ? 1 : 28;
    const addresses: string[] = [];
    for (const answer of data.Answer) {
      if (!answer || typeof answer !== "object" || !Number.isInteger(answer.type) ||
          typeof answer.data !== "string") {
        throw new Error("Cloudflare DNS-over-HTTPS returned a malformed answer record.");
      }
      if (answer.type === expectedType) addresses.push(answer.data);
    }
    return addresses;
  } finally {
    clearTimeout(timeout);
    signal.removeEventListener("abort", abortFromParent);
  }
}

function createCloudflareDnsResolver(
  signal: AbortSignal,
  fetcher: typeof fetch,
): WorkerDnsResolver {
  return {
    resolve4: (hostname) => queryCloudflareDns(hostname, "A", signal, fetcher),
    resolve6: (hostname) => queryCloudflareDns(hostname, "AAAA", signal, fetcher),
  };
}

async function validateCompleteDnsAnswerSet(
  hostname: string,
  resolver: WorkerDnsResolver,
): Promise<void> {
  const resolveFamily = async (resolve: () => Promise<string[]>): Promise<string[]> => {
    try {
      return await resolve();
    } catch (error) {
      // A valid hostname may have no records in one address family.
      // NXDOMAIN, resolver failures, malformed responses and other errors remain fatal.
      if (error && typeof error === "object" && "code" in error && error.code === "ENODATA") {
        return [];
      }
      throw error;
    }
  };
  const [ipv4, ipv6] = await Promise.all([
    resolveFamily(() => resolver.resolve4(hostname)),
    resolveFamily(() => resolver.resolve6(hostname)),
  ]);
  const answers = [...ipv4, ...ipv6];
  if (answers.length === 0) {
    throw new Error("DNS returned an empty public address set.");
  }
  for (const address of answers) {
    if (typeof address !== "string" || !isPublicEgressAddress(address)) {
      throw new Error("DNS returned an unsafe or non-public address.");
    }
  }
}

function validatePublicHttpsUrl(value: string, expectedHostname?: string): URL {
  let url: URL;
  try {
    url = new URL(value);
  } catch {
    throw new Error("Only public HTTPS source pages can be read.");
  }
  const hostname = url.hostname.toLowerCase();
  const ipLiteral = /^\d{1,3}(?:\.\d{1,3}){3}$/.test(hostname) ||
    hostname.includes(":") || hostname.startsWith("[");
  const labels = hostname.split(".");
  if (url.protocol !== "https:" || url.username || url.password ||
      (url.port !== "" && url.port !== "443") ||
      !hostname.includes(".") || hostname.endsWith(".") ||
      hostname.length > 253 || ipLiteral ||
      labels.some((label) => label.length < 1 || label.length > 63 ||
        !/^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?$/.test(label)) ||
      RESERVED_SUFFIXES.some((suffix) => hostname === suffix || hostname.endsWith("." + suffix)) ||
      (expectedHostname !== undefined && hostname !== expectedHostname)) {
    throw new Error("Only same-host public HTTPS pages on port 443 can be read.");
  }
  url.hash = "";
  return url;
}

async function readBoundedBody(response: Response): Promise<Uint8Array> {
  const declared = response.headers.get("content-length");
  if (declared !== null) {
    const size = Number(declared);
    if (!Number.isSafeInteger(size) || size < 0 || size > MAX_SOURCE_BYTES) {
      throw new Error("Official page response exceeds the byte limit.");
    }
  }
  const encoding = String(response.headers.get("content-encoding") || "identity").toLowerCase();
  if (encoding !== "identity") {
    throw new Error("Compressed official page responses are not accepted.");
  }
  if (!response.body) return new Uint8Array();
  const reader = response.body.getReader();
  const chunks: Uint8Array[] = [];
  let total = 0;
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      total += value.byteLength;
      if (total > MAX_SOURCE_BYTES) {
        await reader.cancel();
        throw new Error("Official page response exceeds the byte limit.");
      }
      chunks.push(value);
    }
  } finally {
    reader.releaseLock();
  }
  const result = new Uint8Array(total);
  let offset = 0;
  for (const chunk of chunks) {
    result.set(chunk, offset);
    offset += chunk.byteLength;
  }
  return result;
}

function normalizeExtractedText(value: string, maxLength: number): string {
  return value.replace(/[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]/g, " ")
    .replace(/\s+/g, " ").trim().slice(0, maxLength);
}

/**
 * Free-first Cloudflare edge egress:
 * 1. Fetch complete A and AAAA answer sets over DNS-over-HTTPS and reject the
 *    entire RRset if any returned address is special-purpose or non-global.
 * 2. Fetch through Cloudflare's global Fetch API with redirects disabled.
 * 3. Cloudflare's deployed edge independently blocks its documented private,
 *    loopback, link-local, broadcast and internal Cloudflare destination classes
 *    at connect time. This is an independent guard for those classes, not a
 *    complete IANA special-purpose registry filter.
 * The preflight answer is not bound to the later Fetch socket. A DNS change to a
 * globally reachable special-purpose address between preflight and connection is
 * therefore a residual risk. This path is platform-guarded, not caller-pinned;
 * strict resolver-pinned behavior requires the separately qualified dedicated host.
 */
export async function readOfficialPageWithWorkerEgress(
  sourceUrl: string,
  signal: AbortSignal,
  dependencies: FetchDependencies = {},
): Promise<{ finalUrl: string; httpStatus: number; title: string; text: string }> {
  const timeoutMs = dependencies.timeoutMs ?? 12_000;
  if (!Number.isSafeInteger(timeoutMs) || timeoutMs < 1 || timeoutMs > 12_000) {
    throw new Error("Official-page request timeout is invalid.");
  }
  const requestController = new AbortController();
  const abortFromParent = () => requestController.abort(
    signal.reason || new Error("Official-page read was cancelled."),
  );
  if (signal.aborted) abortFromParent();
  else signal.addEventListener("abort", abortFromParent, { once: true });
  const timeout = setTimeout(
    () => requestController.abort(new Error("Official-page request timed out.")),
    timeoutMs,
  );
  const requestSignal = requestController.signal;
  try {
  const initial = validatePublicHttpsUrl(sourceUrl);
  const originalHostname = initial.hostname;
  const fetcher = dependencies.fetcher || fetch;
  const resolver = dependencies.resolver ||
    createCloudflareDnsResolver(requestSignal, dependencies.dnsFetcher || fetch);
  let current = initial;

  for (let redirectCount = 0; redirectCount <= MAX_REDIRECTS; redirectCount++) {
    if (requestSignal.aborted) {
      throw requestSignal.reason instanceof Error ? requestSignal.reason : new Error("Official-page read was cancelled.");
    }

    // Check every address in both DNS families before each request hop.
    await validateCompleteDnsAnswerSet(current.hostname, resolver);

    let response: Response;
    try {
      response = await fetcher(current.href, {
        method: "GET",
        redirect: "manual",
        signal: requestSignal,
        headers: {
          "Accept": "text/html,application/xhtml+xml,text/plain;q=0.9,*/*;q=0.1",
          "Accept-Encoding": "identity",
          "User-Agent": "JARVIS-Official-Page-Reader/1.0",
        },
      });
    } catch {
      if (requestSignal.aborted) {
        throw requestSignal.reason instanceof Error ? requestSignal.reason : new Error("Official-page read was cancelled.");
      }
      // The deployed Worker egress layer independently rejects private/internal destinations.
      throw new Error("Cloudflare public-network egress rejected the source request.");
    }
    if (requestSignal.aborted) {
      await response.body?.cancel();
      throw requestSignal.reason instanceof Error ? requestSignal.reason : new Error("Official-page request timed out or was cancelled.");
    }

    if (REDIRECT_STATUSES.has(response.status)) {
      if (redirectCount >= MAX_REDIRECTS) {
        await response.body?.cancel();
        throw new Error("Official page exceeded the redirect limit.");
      }
      const location = response.headers.get("location");
      await response.body?.cancel();
      if (!location || location.length > 2048) {
        throw new Error("Official page redirect location is invalid.");
      }
      current = validatePublicHttpsUrl(new URL(location, current).href, originalHostname);
      continue;
    }

    if (!response.ok || response.status !== 200) {
      await response.body?.cancel();
      throw new Error("Official page returned a non-success status.");
    }

    const contentType = String(response.headers.get("content-type") || "")
      .split(";", 1)[0].trim().toLowerCase();
    if (!ALLOWED_MEDIA_TYPES.has(contentType)) {
      await response.body?.cancel();
      throw new Error("Official page returned an unsupported content type.");
    }

    const bytes = await readBoundedBody(response);
    const raw = new TextDecoder("utf-8").decode(bytes);
    if (contentType === "text/plain") {
      return {
        finalUrl: current.href,
        httpStatus: response.status,
        title: "",
        text: normalizeExtractedText(raw, MAX_TEXT_LENGTH),
      };
    }

    // First produce sanitized HTML. A body-level text handler can observe text
    // from descendants during the same streaming pass, even when a descendant
    // element is removed; a second pass guarantees removed content is not extracted.
    const sanitized = new HTMLRewriter()
      .on("script,style,noscript,svg,template,iframe,object,embed", {
        element(element) { element.remove(); },
      })
      // Preserve human-readable separation between block-level text nodes.
      // HTMLRewriter streams text chunks without adding layout whitespace;
      // insert literal spaces at structural boundaries before extraction.
      .on("address,article,aside,blockquote,br,dd,div,dl,dt,fieldset,figcaption,figure,footer,form,h1,h2,h3,h4,h5,h6,header,hr,li,main,nav,ol,p,pre,section,table,tbody,td,tfoot,th,thead,tr,ul", {
        element(element) {
          element.before(" ", { html: false });
          element.after(" ", { html: false });
        },
      })
      .transform(new Response(raw, {
        headers: { "content-type": contentType },
      }));

    let title = "";
    let text = "";
    const extracted = new HTMLRewriter()
      .on("title", {
        text(chunk) {
          if (title.length < MAX_TITLE_LENGTH) title += chunk.text;
        },
      })
      .on("body", {
        text(chunk) {
          if (text.length < MAX_TEXT_LENGTH) text += chunk.text;
        },
      })
      .transform(sanitized);
    await extracted.text();

    return {
      finalUrl: current.href,
      httpStatus: response.status,
      title: normalizeExtractedText(title, MAX_TITLE_LENGTH),
      text: normalizeExtractedText(text, MAX_TEXT_LENGTH),
    };
  }

  throw new Error("Official page redirect processing failed closed.");
  } finally {
    clearTimeout(timeout);
    signal.removeEventListener("abort", abortFromParent);
  }
}


export type PinnedOfficialPageEgressBindings = {
  egress: {
    fetch(input: RequestInfo | URL, init?: RequestInit): Promise<Response>;
  };
  oidc: {
    getToken(): Promise<string>;
  };
};

function createOfficialPageRequestNonce(): string {
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  return Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
}

/**
 * Read through the dedicated resolver-pinned Node service over Workers VPC.
 * This path intentionally has no global-Fetch fallback: an unavailable or
 * misconfigured VPC/OIDC binding must fail closed.
 */
export async function readOfficialPageWithPinnedEgress(
  sourceUrl: string,
  signal: AbortSignal,
  bindings: PinnedOfficialPageEgressBindings,
  timeoutMs = 12_000,
): Promise<{ finalUrl: string; httpStatus: number; title: string; text: string }> {
  if (!Number.isSafeInteger(timeoutMs) || timeoutMs < 1 || timeoutMs > 12_000) {
    throw new Error("Official-page request timeout is invalid.");
  }
  if (!bindings || !bindings.egress || typeof bindings.egress.fetch !== "function" ||
      !bindings.oidc || typeof bindings.oidc.getToken !== "function") {
    throw new Error("Resolver-pinned VPC and OIDC bindings are required.");
  }

  const initial = validatePublicHttpsUrl(sourceUrl);
  const controller = new AbortController();
  const abortFromParent = () => controller.abort(
    signal.reason || new Error("Official-page read was cancelled."),
  );
  if (signal.aborted) abortFromParent();
  else signal.addEventListener("abort", abortFromParent, { once: true });
  const timeout = setTimeout(
    () => controller.abort(new Error("Official-page request timed out.")),
    timeoutMs,
  );
  const requestSignal = controller.signal;
  let rejectAbort: (reason: Error) => void = () => {};
  const abortPromise = new Promise<never>((_, reject) => { rejectAbort = reject; });
  const onAbort = () => rejectAbort(
    requestSignal.reason instanceof Error
      ? requestSignal.reason
      : new Error("Official-page read was cancelled."),
  );
  requestSignal.addEventListener("abort", onAbort, { once: true });
  if (requestSignal.aborted) onAbort();

  try {
    const token = await Promise.race([bindings.oidc.getToken(), abortPromise]);
    if (typeof token !== "string" || token.length < 32 || token.length > 8_192 ||
        !/^[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+$/.test(token)) {
      throw new Error("Cloudflare OIDC binding returned an invalid token.");
    }
    if (requestSignal.aborted) onAbort();

    let response: Response;
    try {
      response = await Promise.race([
        bindings.egress.fetch("https://localhost/v1/read", {
          method: "POST",
          redirect: "manual",
          signal: requestSignal,
          headers: {
            "authorization": "Bearer " + token,
            "content-type": "application/json",
            "x-jarvis-request-nonce": createOfficialPageRequestNonce(),
          },
          body: JSON.stringify({ url: initial.href }),
        }),
        abortPromise,
      ]);
    } catch (error) {
      if (requestSignal.aborted) onAbort();
      throw error;
    }

    if (!(response instanceof Response)) {
      throw new Error("Resolver-pinned VPC returned an invalid response.");
    }
    if (response.status !== 200) {
      await response.body?.cancel();
      throw new Error("Resolver-pinned VPC request failed.");
    }

    const contentType = String(response.headers.get("content-type") || "")
      .split(";", 1)[0].trim().toLowerCase();
    if (!ALLOWED_MEDIA_TYPES.has(contentType)) {
      await response.body?.cancel();
      throw new Error("Resolver-pinned VPC returned an unsupported content type.");
    }
    if (response.headers.get("x-jarvis-http-status") !== "200") {
      await response.body?.cancel();
      throw new Error("Resolver-pinned VPC reported a non-success upstream status.");
    }

    const finalUrlHeader = response.headers.get("x-jarvis-final-url");
    if (typeof finalUrlHeader !== "string" || finalUrlHeader.length < 1 || finalUrlHeader.length > 2048) {
      await response.body?.cancel();
      throw new Error("Resolver-pinned VPC final URL metadata is missing or invalid.");
    }
    let finalUrl: URL;
    try {
      finalUrl = validatePublicHttpsUrl(finalUrlHeader, initial.hostname);
    } catch {
      await response.body?.cancel();
      throw new Error("Resolver-pinned VPC final URL does not match the original public hostname.");
    }

    let bytes: Uint8Array;
    try {
      bytes = await Promise.race([readBoundedBody(response), abortPromise]);
    } catch (error) {
      try { await response.body?.cancel(); } catch { /* Best-effort stream cancellation. */ }
      if (requestSignal.aborted) onAbort();
      throw error;
    }
    const raw = new TextDecoder("utf-8").decode(bytes);
    if (contentType === "text/plain") {
      return {
        finalUrl: finalUrl.href,
        httpStatus: 200,
        title: "",
        text: normalizeExtractedText(raw, MAX_TEXT_LENGTH),
      };
    }

    const sanitized = new HTMLRewriter()
      .on("script,style,noscript,svg,template,iframe,object,embed", {
        element(element) { element.remove(); },
      })
      .on("address,article,aside,blockquote,br,dd,div,dl,dt,fieldset,figcaption,figure,footer,form,h1,h2,h3,h4,h5,h6,header,hr,li,main,nav,ol,p,pre,section,table,tbody,td,tfoot,th,thead,tr,ul", {
        element(element) {
          element.before(" ", { html: false });
          element.after(" ", { html: false });
        },
      })
      .transform(new Response(raw, {
        headers: { "content-type": contentType },
      }));

    let title = "";
    let text = "";
    const extracted = new HTMLRewriter()
      .on("title", {
        text(chunk) {
          if (title.length < MAX_TITLE_LENGTH) title += chunk.text;
        },
      })
      .on("body", {
        text(chunk) {
          if (text.length < MAX_TEXT_LENGTH) text += chunk.text;
        },
      })
      .transform(sanitized);
    await Promise.race([extracted.text(), abortPromise]);

    return {
      finalUrl: finalUrl.href,
      httpStatus: 200,
      title: normalizeExtractedText(title, MAX_TITLE_LENGTH),
      text: normalizeExtractedText(text, MAX_TEXT_LENGTH),
    };
  } finally {
    clearTimeout(timeout);
    requestSignal.removeEventListener("abort", onAbort);
    signal.removeEventListener("abort", abortFromParent);
  }
}
