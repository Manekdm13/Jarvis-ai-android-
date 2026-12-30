/**
 * Request URL policy for JARVIS's read-only browser routes.
 *
 * Hostname checks reject local literals and special-use DNS names, but they do
 * not pin DNS resolution and cannot prevent a public hostname from rebinding to
 * a private address. Public page reading therefore has a separate, default-off
 * deployment gate which may be enabled only after an independent network-layer
 * public-egress control has been qualified.
 */
const NON_NETWORK_SCHEMES = new Set(["about:", "blob:", "data:"]);
const BLOCKED_SUFFIXES = [
  ".localhost", ".local", ".internal", ".test", ".invalid", ".example",
  ".onion", ".home.arpa", ".lan", ".corp", ".nip.io", ".sslip.io",
  ".xip.io", ".localtest.me", ".lvh.me", ".vcap.me", ".traefik.me",
];

const GOOGLE_SEARCH_ALLOWED_HOSTS = [
  "www.google.com",
  "google.com",
  "www.gstatic.com",
  "ssl.gstatic.com",
  "fonts.gstatic.com",
] as const;

function normalizedHostname(value: string): string {
  return value.trim().toLowerCase().replace(/\.$/, "");
}

function parseNetworkUrl(value: string): URL | null {
  try { return new URL(value); } catch { return null; }
}

/** Exact operator opt-in; absent, malformed, or differently-cased values fail closed. */
export function isPublicPageEgressQualified(value: string | undefined): boolean {
  return value === "true";
}

/** True only for the fixed Google search origin and its explicitly named static hosts. */
export function isAllowedGoogleSearchRequestUrl(value: string): boolean {
  const target = parseNetworkUrl(value);
  if (!target) return false;
  if (NON_NETWORK_SCHEMES.has(target.protocol.toLowerCase())) return true;
  if (target.protocol !== "https:" || target.username || target.password) return false;
  if (target.port !== "" && target.port !== "443") return false;
  return (GOOGLE_SEARCH_ALLOWED_HOSTS as readonly string[]).includes(normalizedHostname(target.hostname));
}

export function googleSearchBrowserGuardrails(): {
  allowedDomains: string[];
  allowedDomainSets: string[];
} {
  return {
    allowedDomains: [...GOOGLE_SEARCH_ALLOWED_HOSTS],
    allowedDomainSets: [],
  };
}

export function isAllowedPublicPageRequestUrl(value: string): boolean {
  const target = parseNetworkUrl(value);
  if (!target) return false;

  if (NON_NETWORK_SCHEMES.has(target.protocol.toLowerCase())) return true;
  if (target.protocol !== "https:" || target.username || target.password) return false;
  if (target.port !== "" && target.port !== "443") return false;

  const host = normalizedHostname(target.hostname);
  if (!host || !host.includes(".") || host.length > 253) return false;
  if (host.includes(":") || host.startsWith("[") || host.endsWith("]")) return false;
  // WHATWG treats a numeric or hexadecimal final label as an IPv4 address
  // candidate, including mixed forms such as 0x7f.0.0.1 and service.0x7f.
  const lastLabel = host.substring(host.lastIndexOf(".") + 1);
  if (/^\d+$/.test(lastLabel) || /^0x[0-9a-f]+$/i.test(lastLabel)) return false;
  if (BLOCKED_SUFFIXES.some((suffix) => host === suffix.slice(1) || host.endsWith(suffix))) return false;
  if (host === "localhost" || host === "metadata" || host === "metadata.google.internal") return false;

  const labels = host.split(".");
  if (labels.some((label) => !label || label.length > 63 || !/^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?$/i.test(label))) {
    return false;
  }
  return true;
}

/**
 * Require every browser request, redirect and subresource to remain on the
 * original exact hostname. This deliberately rejects wildcard subdomains and
 * third-party CDN sets: they expand the session's outbound authority.
 */
export function isAllowedPublicPageRequestUrlForHost(value: string, expectedHostname: string): boolean {
  const target = parseNetworkUrl(value);
  if (!target) return false;
  if (NON_NETWORK_SCHEMES.has(target.protocol.toLowerCase())) return true;
  if (!isAllowedPublicPageRequestUrl(value)) return false;
  return normalizedHostname(target.hostname) === normalizedHostname(expectedHostname);
}

/**
 * A completed top-level navigation must end at a real HTTPS URL on the exact
 * source hostname. Browser-local schemes are permitted only as subrequests,
 * never as evidence that a public page was read.
 */
export function isAllowedPublicPageNavigationUrlForHost(value: string, expectedHostname: string): boolean {
  const target = parseNetworkUrl(value);
  if (!target || NON_NETWORK_SCHEMES.has(target.protocol.toLowerCase())) return false;
  return isAllowedPublicPageRequestUrl(value) &&
    normalizedHostname(target.hostname) === normalizedHostname(expectedHostname);
}

/**
 * Browser Run provides hostname allowlists, not an IP-pinning guarantee.
 * The independent deployment gate must remain false until private-IP egress
 * filtering is proved at the network layer. The exact-host allowlist is
 * defense-in-depth, not a substitute for that control.
 */
export function publicPageBrowserGuardrails(value: string): {
  allowedDomains: string[];
  allowedDomainSets: string[];
} {
  if (!isAllowedPublicPageRequestUrl(value)) {
    throw new Error("Only public HTTPS source pages can be given browser guardrails.");
  }
  const target = new URL(value);
  return {
    allowedDomains: [normalizedHostname(target.hostname)],
    allowedDomainSets: [],
  };
}
