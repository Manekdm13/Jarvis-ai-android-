import { isAllowedOfficialPageRequestUrl } from "./official_page_network_policy.ts";

const MAX_EGRESS_RESPONSE_BYTES = 1024 * 1024;
const encoder = new TextEncoder();

function toHex(bytes: ArrayBuffer | Uint8Array): string {
  const view = bytes instanceof Uint8Array ? bytes : new Uint8Array(bytes);
  return Array.from(view, (value) =>
    value.toString(16).padStart(2, "0")).join("");
}

export async function createOfficialPageEgressAuthHeaders(
  body: string,
  secret: string,
  now = Date.now(),
): Promise<Record<string, string>> {
  if (typeof secret !== "string" || encoder.encode(secret).byteLength < 32) {
    throw new Error("Official-page egress HMAC secret is missing or too short.");
  }
  if (!Number.isSafeInteger(now) || now < 1_000_000_000_000) {
    throw new Error("Official-page egress timestamp is invalid.");
  }
  const timestamp = String(now);
  const nonce = toHex(crypto.getRandomValues(new Uint8Array(16)));
  const bodyHash = toHex(await crypto.subtle.digest("SHA-256", encoder.encode(body)));
  const canonical = [timestamp, nonce, bodyHash].join("\n");
  const key = await crypto.subtle.importKey(
    "raw",
    encoder.encode(secret),
    { name: "HMAC", hash: "SHA-256" },
    false,
    ["sign"],
  );
  const signature = toHex(await crypto.subtle.sign("HMAC", key, encoder.encode(canonical)));
  return {
    "content-type": "application/json",
    "x-jarvis-timestamp": timestamp,
    "x-jarvis-nonce": nonce,
    "x-jarvis-body-sha256": bodyHash,
    "x-jarvis-signature": signature,
  };
}

function validateSourceUrl(value: string): URL {
  const target = new URL(value);
  const hostname = target.hostname.toLowerCase();
  const unbracketed = hostname.replace(/^\[|\]$/g, "");
  const isIpLiteral = unbracketed.includes(":") || /^\d{1,3}(?:\.\d{1,3}){3}$/.test(unbracketed);
  const reserved = [".localhost", ".local", ".localdomain", ".internal", ".intranet", ".test", ".invalid", ".example", ".onion", ".home.arpa", ".arpa", ".alt", ".corp", ".lan", ".home", ".private"];
  if (!isAllowedOfficialPageRequestUrl(target.href, hostname) ||
      !hostname.includes(".") || hostname.endsWith(".") || isIpLiteral ||
      reserved.some((suffix) => hostname === suffix.slice(1) || hostname.endsWith(suffix))) {
    throw new Error("Only public HTTPS source pages can be read.");
  }
  target.hash = "";
  return target;
}

function validateEgressEndpoint(value: string, allowedHostname: string): URL {
  const expectedHost = typeof allowedHostname === "string"
    ? allowedHostname.trim().toLowerCase()
    : "";
  let expectedUrl: URL;
  try {
    expectedUrl = new URL("https://" + expectedHost);
  } catch {
    throw new Error("Official-page egress allowed hostname is invalid.");
  }
  const labels = expectedHost.split(".");
  if (!expectedHost || expectedUrl.hostname !== expectedHost ||
      expectedUrl.pathname !== "/" || expectedUrl.search || expectedUrl.hash ||
      expectedUrl.username || expectedUrl.password || expectedUrl.port ||
      !expectedHost.includes(".") || expectedHost.endsWith(".") ||
      labels.some((label) => label.length < 1 || label.length > 63 ||
        !/^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?$/.test(label))) {
    throw new Error("Official-page egress allowed hostname must be a canonical DNS hostname without a port or path.");
  }

  const endpoint = new URL(value);
  const endpointHost = endpoint.hostname.toLowerCase();
  const endpointIsIp = endpointHost.includes(":") || /^[0-9.]+$/.test(endpointHost);
  const endpointReserved = [".localhost", ".local", ".localdomain", ".internal", ".intranet", ".test", ".invalid", ".example", ".onion", ".arpa", ".alt", ".corp", ".lan", ".home", ".private"];
  const endpointIsReserved = endpointReserved.some((suffix) => endpointHost === suffix.slice(1) || endpointHost.endsWith(suffix));
  if (endpoint.protocol !== "https:" || endpoint.username || endpoint.password ||
      (endpoint.port !== "" && endpoint.port !== "443") ||
      endpoint.pathname !== "/v1/read" || endpoint.search || endpoint.hash ||
      endpointHost !== expectedHost || endpointIsIp || endpointIsReserved) {
    throw new Error("Official-page egress endpoint must use the configured HTTPS host and /v1/read path.");
  }
  return endpoint;
}

async function readBoundedBody(response: Response): Promise<Uint8Array> {
  const declared = response.headers.get("content-length");
  if (declared !== null) {
    const size = Number(declared);
    if (!Number.isSafeInteger(size) || size < 0 || size > MAX_EGRESS_RESPONSE_BYTES) {
      throw new Error("Official-page egress response exceeds the byte limit.");
    }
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
      if (total > MAX_EGRESS_RESPONSE_BYTES) {
        await reader.cancel();
        throw new Error("Official-page egress response exceeds the byte limit.");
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

export async function readOfficialPageViaEgress(
  env: {
    OFFICIAL_PAGE_EGRESS_URL?: string;
    OFFICIAL_PAGE_EGRESS_ALLOWED_HOST?: string;
    OFFICIAL_PAGE_EGRESS_HMAC_SECRET?: string;
    OFFICIAL_PAGE_EGRESS_ACCESS_CLIENT_ID?: string;
    OFFICIAL_PAGE_EGRESS_ACCESS_CLIENT_SECRET?: string;
  },
  sourceUrl: string,
  signal: AbortSignal,
  fetcher: typeof fetch = fetch,
): Promise<{ finalUrl: string; httpStatus: number; title: string; text: string }> {
  const target = validateSourceUrl(sourceUrl);
  if (!env.OFFICIAL_PAGE_EGRESS_URL || !env.OFFICIAL_PAGE_EGRESS_ALLOWED_HOST ||
      !env.OFFICIAL_PAGE_EGRESS_HMAC_SECRET || !env.OFFICIAL_PAGE_EGRESS_ACCESS_CLIENT_ID ||
      !env.OFFICIAL_PAGE_EGRESS_ACCESS_CLIENT_SECRET) {
    throw new Error("Resolver-pinned official-page egress is not configured.");
  }
  // Pin the credential-bearing request to a separately configured hostname.
  // A URL edit alone must never redirect Cloudflare Access credentials to
  // another HTTPS host.
  const endpoint = validateEgressEndpoint(
    env.OFFICIAL_PAGE_EGRESS_URL,
    env.OFFICIAL_PAGE_EGRESS_ALLOWED_HOST,
  );
  const body = JSON.stringify({ url: target.href });
  const auth = await createOfficialPageEgressAuthHeaders(body, env.OFFICIAL_PAGE_EGRESS_HMAC_SECRET);
  const response = await fetcher(endpoint.href, {
    method: "POST",
    headers: {
      ...auth,
      "CF-Access-Client-Id": env.OFFICIAL_PAGE_EGRESS_ACCESS_CLIENT_ID,
      "CF-Access-Client-Secret": env.OFFICIAL_PAGE_EGRESS_ACCESS_CLIENT_SECRET,
    },
    body,
    redirect: "error",
    signal,
  });
  if (!response.ok) throw new Error("Official-page egress request failed closed.");
  const finalUrl = response.headers.get("x-jarvis-final-url") || "";
  if (!isAllowedOfficialPageRequestUrl(finalUrl, target.hostname)) {
    throw new Error("Official-page egress returned an unapproved final URL.");
  }
  const httpStatus = Number(response.headers.get("x-jarvis-http-status"));
  if (httpStatus !== 200) throw new Error("Official-page egress returned an unexpected origin status.");
  const contentType = String(response.headers.get("content-type") || "").split(";", 1)[0].trim().toLowerCase();
  if (!["text/html", "application/xhtml+xml", "text/plain"].includes(contentType)) {
    throw new Error("Official-page egress returned an unsupported content type.");
  }
  const bytes = await readBoundedBody(response);
  const raw = new TextDecoder("utf-8").decode(bytes);
  if (contentType === "text/plain") {
    return { finalUrl, httpStatus, title: "", text: normalizeExtractedText(raw, 1800) };
  }

  const sanitized = new HTMLRewriter()
    .on("script,style,noscript,svg,template,iframe,object,embed", {
      element(element) { element.remove(); },
    })
    .transform(new Response(raw, { headers: { "content-type": contentType } }));

  let title = "";
  let text = "";
  const extracted = new HTMLRewriter()
    .on("title", { text(chunk) { if (title.length < 240) title += chunk.text; } })
    .on("body", { text(chunk) { if (text.length < 1800) text += chunk.text; } })
    .transform(sanitized);
  await extracted.text();
  return {
    finalUrl,
    httpStatus,
    title: normalizeExtractedText(title, 240),
    text: normalizeExtractedText(text, 1800),
  };
}
