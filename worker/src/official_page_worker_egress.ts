import dns from "node:dns";
import { isIP } from "node:net";
import { resolveValidatedAddresses, type WorkerDnsResolver } from "../official-page-egress/src/dns-policy.mjs";

const MAX_SOURCE_BYTES = 1024 * 1024;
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

type FetchDependencies = {
  resolver?: WorkerDnsResolver;
  fetcher?: typeof fetch;
};

function createCloudflareDnsResolver(): WorkerDnsResolver {
  // Cloudflare Workers' node:dns resolver uses Cloudflare DNS over HTTPS.
  // Resolve both complete address families before each outbound request.
  return {
    resolve4: (hostname) => dns.promises.resolve4(hostname),
    resolve6: (hostname) => dns.promises.resolve6(hostname),
  };
}

function validatePublicHttpsUrl(value: string, expectedHostname?: string): URL {
  let url: URL;
  try {
    url = new URL(value);
  } catch {
    throw new Error("Only public HTTPS source pages can be read.");
  }
  const hostname = url.hostname.toLowerCase();
  const ipLiteral = isIP(hostname.replace(/^\[|\]$/g, "")) !== 0;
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
 * 1. Validate every A and AAAA answer before each hop.
 * 2. Fetch through the Workers global Fetch API with redirects disabled.
 * 3. Cloudflare's deployed Worker egress layer independently blocks private,
 *    loopback, link-local, broadcast and internal Cloudflare destinations.
 * The platform network filter protects the resolution-to-connect interval;
 * this code does not claim that global fetch provides a caller-pinned socket.
 */
export async function readOfficialPageWithWorkerEgress(
  sourceUrl: string,
  signal: AbortSignal,
  dependencies: FetchDependencies = {},
): Promise<{ finalUrl: string; httpStatus: number; title: string; text: string }> {
  const initial = validatePublicHttpsUrl(sourceUrl);
  const originalHostname = initial.hostname;
  const resolver = dependencies.resolver || createCloudflareDnsResolver();
  const fetcher = dependencies.fetcher || fetch;
  let current = initial;

  for (let redirectCount = 0; redirectCount <= MAX_REDIRECTS; redirectCount++) {
    if (signal.aborted) throw new Error("Official page read was cancelled.");

    // Reject the entire A/AAAA RRset if any answer is unsafe or malformed.
    await resolveValidatedAddresses(current.hostname, resolver);

    let response: Response;
    try {
      response = await fetcher(current.href, {
        method: "GET",
        redirect: "manual",
        signal,
        headers: {
          "Accept": "text/html,application/xhtml+xml,text/plain;q=0.9,*/*;q=0.1",
          "Accept-Encoding": "identity",
          "User-Agent": "JARVIS-Official-Page-Reader/1.0",
        },
      });
    } catch {
      // Cloudflare's deployed global fetch applies network-level private/internal
      // destination protections in addition to the preflight DNS policy.
      throw new Error("Cloudflare public-network egress rejected the source request.");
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

    let title = "";
    let text = "";
    const transformed = new HTMLRewriter()
      .on("script,style,noscript,svg,template", {
        element(element) { element.remove(); },
      })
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
      .transform(new Response(raw, {
        headers: { "content-type": contentType },
      }));
    await transformed.text();

    return {
      finalUrl: current.href,
      httpStatus: response.status,
      title: normalizeExtractedText(title, MAX_TITLE_LENGTH),
      text: normalizeExtractedText(text, MAX_TEXT_LENGTH),
    };
  }

  throw new Error("Official page redirect processing failed closed.");
}
