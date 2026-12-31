/**
 * URL policy for read-only Cloudflare Browser navigation.
 *
 * Validate every browser request, not just the initial URL and final landing
 * page: redirects and subresources can otherwise reach local control planes.
 */
export function isSafePublicBrowserUrl(raw: string): boolean {
  let target: URL;
  try {
    target = new URL(raw);
  } catch {
    return false;
  }

  if (target.protocol !== "https:" || target.username || target.password ||
      target.port && target.port !== "443") return false;

  const hostname = target.hostname.toLowerCase();
  if (!hostname || hostname.endsWith(".") || !hostname.includes(".") ||
      hostname.includes(":")) return false;

  if (hostname === "localhost" || hostname.endsWith(".localhost") ||
      hostname.endsWith(".local") || hostname.endsWith(".internal") ||
      hostname.endsWith(".test") || hostname.endsWith(".invalid") ||
      hostname.endsWith(".example") || hostname.endsWith(".lan") ||
      hostname.endsWith(".home") || hostname.endsWith(".corp") ||
      hostname.endsWith(".private") || hostname.endsWith(".intranet") ||
      hostname.endsWith(".home.arpa") || hostname.endsWith(".onion")) return false;

  // Reject every IPv4 literal, including private, loopback, link-local, and
  // public addresses. Research should use a DNS hostname with HTTPS.
  if (/^\d{1,3}(?:\.\d{1,3}){3}$/.test(hostname)) return false;

  return true;
}

export async function installBrowserRequestPolicy(page: any): Promise<void> {
  await page.setBypassServiceWorker(true);
  await page.setRequestInterception(true);
  page.on("request", (request: any) => {
    if (typeof request.isInterceptResolutionHandled === "function" &&
        request.isInterceptResolutionHandled()) return;
    const safe = isSafePublicBrowserUrl(request.url());
    const action = safe ? request.continue() : request.abort("blockedbyclient");
    void action.catch(() => {
      // The page may close while a request is being intercepted.
    });
  });
}

/** Exact per-session host allowlist for Cloudflare Browser Run guardrails. */
export function browserGuardrailsForUrl(raw: string): { allowedDomains: string[] } {
  const target = new URL(raw);
  if (!isSafePublicBrowserUrl(target.href)) {
    throw new Error("Browser guardrails require a public HTTPS target.");
  }
  const hostname = target.hostname.toLowerCase();
  const allowedDomains = new Set([hostname]);
  if (hostname.startsWith("www.")) {
    allowedDomains.add(hostname.slice(4));
  } else {
    allowedDomains.add("www." + hostname);
  }
  return { allowedDomains: [...allowedDomains] };
}
