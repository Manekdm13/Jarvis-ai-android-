import https from "node:https";
import { isIP } from "node:net";
import { randomInt } from "node:crypto";
import { performance } from "node:perf_hooks";
import { createEgressResolver, resolveValidatedAddresses } from "./dns-policy.mjs";

const REDIRECT_STATUSES = new Set([301, 302, 303, 307, 308]);
const ALLOWED_MEDIA_TYPES = new Set(["text/html", "application/xhtml+xml", "text/plain"]);
const SUPPORTED_MEDIA_TYPES = new Set([...ALLOWED_MEDIA_TYPES, "application/json", "application/jwk-set+json", "application/dns-json"]);
const DEFAULT_MAX_BYTES = 1024 * 1024;
const DEFAULT_TIMEOUT_MS = 12_000;
const MAX_REDIRECTS = 3;

function validatePublicHttpsUrl(value, expectedHostname) {
  let url;
  try { url = new URL(value); } catch { throw new Error("Invalid source URL"); }
  const hostname = url.hostname.toLowerCase();
  if (expectedHostname && hostname !== expectedHostname) {
    throw new Error("Cross-host redirect is not allowed");
  }
  const ipHost = hostname.replace(/^\[|\]$/g, "");
  const labels = hostname.split(".");
  const reservedSuffixes = ["localhost", "local", "localdomain", "internal", "intranet", "test", "invalid", "example", "onion", "home.arpa", "arpa", "alt", "corp", "lan", "home", "private"];
  if (url.protocol !== "https:" || url.username || url.password ||
      (url.port !== "" && url.port !== "443") || !hostname.includes(".") ||
      hostname.endsWith(".") || hostname.length > 253 || isIP(ipHost) !== 0 ||
      hostname.includes(":") || labels.some((label) => label.length < 1 || label.length > 63 ||
        !/^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?$/.test(label)) ||
      reservedSuffixes.some((suffix) => hostname === suffix || hostname.endsWith("." + suffix))) {
    throw new Error("Only public HTTPS hostnames on port 443 can be read");
  }
  url.hash = "";
  return url;
}

/** Node's socket lookup callback returns only the prevalidated IP; it never resolves DNS. */
export function createPinnedLookup(expectedHostname, answer) {
  const hostname = expectedHostname.toLowerCase();
  return (requestedHostname, options, callback) => {
    if (typeof requestedHostname !== "string" || requestedHostname.toLowerCase() !== hostname) {
      callback(new Error("Pinned DNS hostname mismatch"));
      return;
    }
    if (!answer || ![4, 6].includes(answer.family) || isIP(answer.address) !== answer.family) {
      callback(new Error("Pinned DNS answer is invalid"));
      return;
    }
    if (options?.all) callback(null, [{ address: answer.address, family: answer.family }]);
    else callback(null, answer.address, answer.family);
  };
}

function requestOnce(url, answer, { requestImpl, signal, timeoutMs, maxBytes, allowedMediaTypes, accept }) {
  return new Promise((resolve, reject) => {
    let request;
    let responseStarted = false;
    let settled = false;
    const finish = (error, value) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      signal?.removeEventListener("abort", onAbort);
      if (error) reject(error);
      else resolve(value);
    };
    const onAbort = () => {
      const error = signal.reason instanceof Error ? signal.reason : new Error("Official page read aborted");
      request?.destroy(error);
      finish(error);
    };
    const timer = setTimeout(() => {
      const error = new Error("Official page request timed out");
      request?.destroy(error);
      finish(error);
    }, timeoutMs);
    if (signal?.aborted) return onAbort();
    signal?.addEventListener("abort", onAbort, { once: true });

    try {
      const options = {
        method: "GET",
        agent: false,
        lookup: createPinnedLookup(url.hostname, answer),
        servername: url.hostname,
        rejectUnauthorized: true,
        minVersion: "TLSv1.2",
        maxHeaderSize: 16 * 1024,
        timeout: timeoutMs,
        headers: {
          "Accept": accept || "text/html,application/xhtml+xml,text/plain;q=0.9,*/*;q=0.1",
          "Accept-Encoding": "identity",
          "User-Agent": "JARVIS-Official-Page-Reader/1.0",
          "Connection": "close",
        },
      };
      request = requestImpl(url, options, (response) => {
        responseStarted = true;
        const statusCode = Number(response.statusCode || 0);
        const headers = response.headers || {};
        if (REDIRECT_STATUSES.has(statusCode)) {
          const location = headers.location;
          response.destroy();
          finish(null, { statusCode, headers, body: Buffer.alloc(0), location });
          return;
        }
        const encoding = String(headers["content-encoding"] || "identity").toLowerCase();
        if (encoding !== "identity") {
          response.destroy();
          finish(new Error("Compressed official page responses are not accepted"));
          return;
        }
        const mediaType = String(headers["content-type"] || "").split(";", 1)[0].trim().toLowerCase();
        if (!allowedMediaTypes.has(mediaType)) {
          response.destroy();
          finish(new Error("Unsupported content type from official page"));
          return;
        }
        const contentLength = headers["content-length"] === undefined ? null : Number(headers["content-length"]);
        if (contentLength !== null && (!Number.isSafeInteger(contentLength) || contentLength < 0 || contentLength > maxBytes)) {
          response.destroy();
          finish(new Error("Official page response exceeds the byte limit"));
          return;
        }
        const chunks = [];
        let total = 0;
        response.on("data", (chunk) => {
          if (settled) return;
          const buffer = Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk);
          total += buffer.length;
          if (total > maxBytes) {
            const error = new Error("Official page response exceeds the byte limit");
            response.destroy(error);
            request.destroy(error);
            finish(error);
            return;
          }
          chunks.push(buffer);
        });
        response.on("end", () => finish(null, {
          statusCode,
          headers,
          body: Buffer.concat(chunks, total),
        }));
        response.on("error", (error) => finish(error));
      });
      request.on("error", (error) => {
        if (!responseStarted) {
          const retryable = new Error(error?.message || "HTTPS connection failed", { cause: error });
          retryable.retryable = true;
          retryable.code = error?.code;
          finish(retryable);
        } else {
          finish(error);
        }
      });
      request.end();
    } catch (error) {
      finish(error);
    }
  });
}

export async function fetchPinnedHttps(value, options = {}) {
  const maxBytes = options.maxBytes ?? DEFAULT_MAX_BYTES;
  const timeoutMs = options.timeoutMs ?? DEFAULT_TIMEOUT_MS;
  const maxRedirects = options.maxRedirects ?? MAX_REDIRECTS;
  const allowedMediaTypes = options.allowedMediaTypes ?? [...ALLOWED_MEDIA_TYPES];
  const accept = options.accept;
  if (!Array.isArray(allowedMediaTypes) || allowedMediaTypes.length < 1 ||
      allowedMediaTypes.some((type) => typeof type !== "string" || !SUPPORTED_MEDIA_TYPES.has(type)) ||
      (accept !== undefined && (typeof accept !== "string" || accept.length > 256))) {
    throw new Error("Official page media policy is invalid");
  }
  if (!Number.isSafeInteger(maxBytes) || maxBytes < 1 || maxBytes > DEFAULT_MAX_BYTES ||
      !Number.isSafeInteger(timeoutMs) || timeoutMs < 100 || timeoutMs > DEFAULT_TIMEOUT_MS ||
      !Number.isInteger(maxRedirects) || maxRedirects < 0 || maxRedirects > MAX_REDIRECTS) {
    throw new Error("Official page request limits are invalid");
  }
  const initial = validatePublicHttpsUrl(value);
  const originalHostname = initial.hostname;
  const ownsResolver = !options.resolver;
  const resolver = options.resolver || options.resolverFactory?.() || createEgressResolver();
  const requestImpl = options.requestImpl || https.request;
  const deadline = performance.now() + timeoutMs;
  let current = initial;

  for (let redirectCount = 0; redirectCount <= maxRedirects; redirectCount++) {
    if (options.signal?.aborted) throw new Error("Official page read aborted");
    const dnsRemaining = deadline - performance.now();
    if (dnsRemaining <= 0) throw new Error("Official page request timed out during DNS resolution");
    let dnsTimer;
    let abortHandler;
    const dnsTimeout = new Promise((_, reject) => {
      dnsTimer = setTimeout(() => reject(new Error("Official page DNS resolution timed out")), dnsRemaining);
    });
    const dnsAbort = new Promise((_, reject) => {
      if (!options.signal) return;
      abortHandler = () => reject(new Error("Official page read aborted during DNS resolution"));
      if (options.signal.aborted) abortHandler();
      else options.signal.addEventListener("abort", abortHandler, { once: true });
    });
    let answers;
    try {
      answers = await Promise.race([resolveValidatedAddresses(current.hostname, resolver), dnsTimeout, dnsAbort]);
    } catch (error) {
      // Each production request owns its Resolver, so cancellation cannot disrupt
      // another request's A/AAAA lookups when the client disconnects or times out.
      if (ownsResolver) resolver.cancel();
      throw error;
    } finally {
      clearTimeout(dnsTimer);
      if (abortHandler) options.signal.removeEventListener("abort", abortHandler);
    }
    const candidates = [...answers];
    for (let index = candidates.length - 1; index > 0; index--) {
      const swap = randomInt(index + 1);
      [candidates[index], candidates[swap]] = [candidates[swap], candidates[index]];
    }
    let response;
    let lastError;
    for (const candidate of candidates) {
      const remaining = deadline - performance.now();
      if (remaining <= 0) throw lastError || new Error("Official page request timed out");
      try {
        response = await requestOnce(current, candidate, {
          requestImpl,
          signal: options.signal,
          timeoutMs: remaining,
          maxBytes,
          allowedMediaTypes: new Set(allowedMediaTypes),
          accept,
        });
        break;
      } catch (error) {
        lastError = error;
        if (!error?.retryable || options.signal?.aborted || performance.now() >= deadline || /timed out/i.test(error?.message || "")) throw error;
      }
    }
    if (!response) throw lastError || new Error("No validated DNS address could be reached");
    if (REDIRECT_STATUSES.has(response.statusCode)) {
      if (redirectCount >= maxRedirects) throw new Error("Official page exceeded the redirect limit");
      if (typeof response.location !== "string" || response.location.length > 2048) {
        throw new Error("Official page redirect location is invalid");
      }
      const next = validatePublicHttpsUrl(new URL(response.location, current).href, originalHostname);
      current = next;
      continue;
    }
    if (response.statusCode < 200 || response.statusCode >= 300) {
      throw new Error("Official page returned a non-success status");
    }
    return {
      finalUrl: current.href,
      statusCode: response.statusCode,
      contentType: String(response.headers["content-type"] || "").split(";", 1)[0].trim().toLowerCase(),
      body: response.body,
    };
  }
  throw new Error("Official page redirect processing failed closed");
}
