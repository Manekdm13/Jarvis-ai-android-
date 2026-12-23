import dns from "node:dns";
import https from "node:https";
import { fetchPinnedHttps } from "../official-page-egress/src/pinned-fetch.mjs";
import { isAllowedOfficialPageRequestUrl } from "./official_page_network_policy.ts";

const MAX_SOURCE_BYTES = 1024 * 1024;
const MAX_TITLE_LENGTH = 240;
const MAX_TEXT_LENGTH = 1800;

type WorkerResolver = {
  resolve4(hostname: string): Promise<string[]>;
  resolve6(hostname: string): Promise<string[]>;
};

type FetchDependencies = {
  resolver?: WorkerResolver;
  requestImpl?: (url: URL, options: Record<string, unknown>, callback: (response: any) => void) => any;
};

function createCloudflareDnsResolver(): WorkerResolver {
  // Cloudflare Workers' node:dns resolver uses Cloudflare DNS over HTTPS at 1.1.1.1.
  // Each address family is resolved separately so both complete answer sets are checked.
  return {
    resolve4: (hostname) => dns.promises.resolve4(hostname),
    resolve6: (hostname) => dns.promises.resolve6(hostname),
  };
}

export function createCloudflarePinnedRequestImpl(
  requester: (...args: any[]) => any = (https.request as any),
): NonNullable<FetchDependencies["requestImpl"]> {
  return (url, options, callback) => {
    // Workers' TLS runtime always validates public CA chains and hostnames. It does not
    // implement Node's rejectUnauthorized option; omitting it retains mandatory verification.
    // The explicit servername remains the original hostname while lookup returns only the
    // already-validated address, preserving SNI and certificate identity without a second DNS lookup.
    const workerOptions = { ...options };
    // Workerd enforces its own bounded HTTP parser and rejects Node's maxHeaderSize option.
    // Certificate-chain and hostname validation remain mandatory in the Workers TLS runtime.
    delete workerOptions.rejectUnauthorized;
    delete workerOptions.maxHeaderSize;
    return requester(url, workerOptions, callback);
  };
}

function normalizeExtractedText(value: string, maxLength: number): string {
  return value.replace(/[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]/g, " ")
    .replace(/\s+/g, " ").trim().slice(0, maxLength);
}

/**
 * Resolve complete A/AAAA records, validate every address, and make the HTTPS
 * socket use only a pinned IP. This runs inside the existing JARVIS Worker:
 * no custom hostname, tunnel, public proxy, Linux VM, or separate secret is needed.
 */
export async function readOfficialPageWithWorkerEgress(
  sourceUrl: string,
  signal: AbortSignal,
  dependencies: FetchDependencies = {},
): Promise<{ finalUrl: string; httpStatus: number; title: string; text: string }> {
  let target: URL;
  try {
    target = new URL(sourceUrl);
  } catch {
    throw new Error("Only public HTTPS source pages can be read.");
  }
  if (target.protocol !== "https:" || target.username || target.password ||
      (target.port !== "" && target.port !== "443") ||
      !target.hostname.includes(".") || target.hostname.endsWith(".")) {
    throw new Error("Only public HTTPS source pages can be read.");
  }
  target.hash = "";

  const page = await fetchPinnedHttps(target.href, {
    resolver: dependencies.resolver || createCloudflareDnsResolver(),
    requestImpl: dependencies.requestImpl || createCloudflarePinnedRequestImpl(),
    signal,
    maxBytes: MAX_SOURCE_BYTES,
    timeoutMs: 12_000,
    maxRedirects: 3,
  });

  if (!isAllowedOfficialPageRequestUrl(page.finalUrl, target.hostname)) {
    throw new Error("Pinned egress returned an unapproved final URL.");
  }
  if (page.statusCode !== 200 ||
      !["text/html", "application/xhtml+xml", "text/plain"].includes(page.contentType) ||
      page.body.byteLength > MAX_SOURCE_BYTES) {
    throw new Error("Pinned egress returned an unsupported response.");
  }

  const raw = new TextDecoder("utf-8").decode(page.body);
  if (page.contentType === "text/plain") {
    return {
      finalUrl: page.finalUrl,
      httpStatus: page.statusCode,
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
      headers: { "content-type": page.contentType },
    }));
  await transformed.text();

  return {
    finalUrl: page.finalUrl,
    httpStatus: page.statusCode,
    title: normalizeExtractedText(title, MAX_TITLE_LENGTH),
    text: normalizeExtractedText(text, MAX_TEXT_LENGTH),
  };
}
