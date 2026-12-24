import { createRemoteJWKSet, customFetch, jwtVerify } from "jose";
import { fetchPinnedHttps } from "./pinned-fetch.mjs";

const ALLOWED_JWKS_MEDIA_TYPES = new Set(["application/json", "application/jwk-set+json"]);
const TOKEN_PATTERN = /^[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+$/;

function validateIssuer(issuer) {
  if (typeof issuer !== "string" ||
      !/^https:\/\/oidc\.cloudflare\.com\/accounts\/[a-f0-9]{32}$/.test(issuer)) {
    throw new Error("OIDC issuer must be the exact Cloudflare account issuer");
  }
  return issuer;
}

function normalizeInputUrl(input) {
  if (input instanceof Request) return new URL(input.url);
  if (input instanceof URL) return new URL(input.href);
  return new URL(String(input));
}

/**
 * Fetch the account JWKS through the same resolver-validated, socket-pinned
 * HTTPS transport as official pages. The URL is derived from the issuer and
 * cannot be overridden by the JWT header or caller.
 */
export function createPinnedJwksFetcher({ issuer, fetchPinned = fetchPinnedHttps } = {}) {
  const normalizedIssuer = validateIssuer(issuer);
  if (typeof fetchPinned !== "function") throw new Error("Pinned JWKS transport is required");
  const jwksUrl = new URL(normalizedIssuer + "/.well-known/jwks.json");

  return async (input, init = {}) => {
    const url = normalizeInputUrl(input);
    const method = String(init.method || (input instanceof Request ? input.method : "GET")).toUpperCase();
    if (url.href !== jwksUrl.href || method !== "GET" || init.body !== undefined ||
        (input instanceof Request && input.body !== null)) {
      throw new Error("Unexpected OIDC JWKS request");
    }
    const result = await fetchPinned(url.href, {
      maxBytes: 64 * 1024,
      timeoutMs: 5_000,
      maxRedirects: 0,
      allowedMediaTypes: [...ALLOWED_JWKS_MEDIA_TYPES],
      accept: "application/json",
      signal: init.signal,
    });
    if (result.statusCode !== 200 || result.finalUrl !== jwksUrl.href ||
        !ALLOWED_JWKS_MEDIA_TYPES.has(result.contentType)) {
      throw new Error("OIDC JWKS response failed closed");
    }
    return new Response(result.body, {
      status: 200,
      headers: {
        "content-type": "application/json",
        "cache-control": "no-store",
      },
    });
  };
}

export function createWorkerOidcVerifier({
  issuer,
  audience,
  workerId,
  fetchImpl,
  clockTolerance = 5,
} = {}) {
  const normalizedIssuer = validateIssuer(issuer);
  if (typeof audience !== "string" || audience.length < 1 || audience.length > 256 ||
      /\s/.test(audience)) {
    throw new Error("OIDC audience is invalid");
  }
  if (typeof workerId !== "string" || !/^[A-Za-z0-9._-]{1,128}$/.test(workerId)) {
    throw new Error("OIDC Worker ID is invalid");
  }
  if (typeof fetchImpl !== "function") {
    throw new Error("Pinned OIDC JWKS fetcher is required");
  }
  if (!Number.isFinite(clockTolerance) || clockTolerance < 0 || clockTolerance > 30) {
    throw new Error("OIDC clock tolerance is invalid");
  }

  const jwksUrl = new URL(normalizedIssuer + "/.well-known/jwks.json");
  const secureFetch = async (input, init = {}) => {
    const url = normalizeInputUrl(input);
    const method = String(init.method || (input instanceof Request ? input.method : "GET")).toUpperCase();
    if (url.href !== jwksUrl.href || method !== "GET" || init.body !== undefined ||
        (input instanceof Request && input.body !== null)) {
      throw new Error("Unexpected OIDC JWKS request");
    }
    const response = await fetchImpl(url, init);
    if (!(response instanceof Response) || !response.ok) {
      throw new Error("OIDC JWKS retrieval failed");
    }
    const mediaType = String(response.headers.get("content-type") || "")
      .split(";", 1)[0].trim().toLowerCase();
    if (!ALLOWED_JWKS_MEDIA_TYPES.has(mediaType)) {
      throw new Error("OIDC JWKS content type is invalid");
    }
    return response;
  };

  const jwks = createRemoteJWKSet(jwksUrl, {
    [customFetch]: secureFetch,
    timeoutDuration: 5_000,
    cacheMaxAge: 300_000,
    cooldownDuration: 30_000,
  });
  const expectedSubject = "worker:" + workerId;

  return async (token) => {
    if (typeof token !== "string" || token.length > 8_192 || !TOKEN_PATTERN.test(token)) {
      throw new Error("Invalid Cloudflare Worker bearer token");
    }
    const { payload, protectedHeader } = await jwtVerify(token, jwks, {
      issuer: normalizedIssuer,
      audience,
      subject: expectedSubject,
      algorithms: ["ES256"],
      requiredClaims: ["exp", "iss", "aud", "sub"],
      clockTolerance,
    });
    if (protectedHeader.alg !== "ES256" || payload.execution !== "deployed" ||
        payload.sub !== expectedSubject) {
      throw new Error("Unauthorized Cloudflare Worker identity");
    }
    return payload;
  };
}
