/**
 * URL policy for read-only Cloudflare Browser navigation.
 *
 * Validate every browser request, not just the initial URL and final landing
 * page: redirects and subresources can otherwise reach local control planes.
 * Browser Run guardrails are hostname-based, so also resolve each hostname
 * through Cloudflare DoH and reject any non-public A/AAAA answer.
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

  if (hostname === "localhost" || hostname.endsWith(".localhost") || hostname.endsWith(".localdomain") ||
      hostname.endsWith(".local") || hostname.endsWith(".internal") ||
      hostname.endsWith(".test") || hostname.endsWith(".invalid") ||
      hostname.endsWith(".example") || hostname.endsWith(".lan") ||
      hostname.endsWith(".home") || hostname.endsWith(".corp") ||
      hostname.endsWith(".private") || hostname.endsWith(".intranet") ||
      hostname.endsWith(".home.arpa") || hostname.endsWith(".onion") ||
      hostname.endsWith(".nip.io") || hostname.endsWith(".sslip.io") ||
      hostname.endsWith(".xip.io") || hostname.endsWith(".localtest.me") ||
      hostname.endsWith(".lvh.me") || hostname.endsWith(".vcap.me") ||
      hostname.endsWith(".traefik.me")) return false;

  // WHATWG URL parsing canonicalizes legacy numeric IPv4 forms to dotted IPv4.
  if (/^\d{1,3}(?:\.\d{1,3}){3}$/.test(hostname)) return false;

  return true;
}

function isPublicIpv4Address(raw: string): boolean {
  const parts = raw.split(".");
  if (parts.length !== 4) return false;
  const octets = parts.map(part => Number(part));
  if (octets.some((part, index) =>
    !Number.isInteger(part) || part < 0 || part > 255 || String(part) !== parts[index]
  )) return false;

  const [a, b, c] = octets;
  if (a === 0 || a === 10 || a === 127 || a >= 224 ||
      (a === 100 && b >= 64 && b <= 127) ||
      (a === 169 && b === 254) ||
      (a === 172 && b >= 16 && b <= 31) ||
      (a === 192 && (b === 0 || b === 168)) ||
      (a === 192 && b === 0 && c === 2) ||
      (a === 192 && b === 88 && c === 99) ||
      (a === 198 && (b === 18 || b === 19 || (b === 51 && c === 100))) ||
      (a === 203 && b === 0 && c === 113)) return false;
  return true;
}

function ipv6ToBigInt(raw: string): bigint | null {
  let address = raw.toLowerCase().replace(/^\[|\]$/g, "");
  if (address.includes("%")) return null;

  // Expand an embedded dotted IPv4 tail into its two hexadecimal groups.
  if (address.includes(".")) {
    const splitAt = address.lastIndexOf(":");
    if (splitAt < 0) return null;
    const ipv4 = address.slice(splitAt + 1);
    if (!isPublicIpv4Address(ipv4)) return null;
    const octets = ipv4.split(".").map(Number);
    const high = ((octets[0] << 8) | octets[1]).toString(16);
    const low = ((octets[2] << 8) | octets[3]).toString(16);
    address = address.slice(0, splitAt + 1) + high + ":" + low;
  }

  const doubleColon = address.indexOf("::");
  if (doubleColon !== address.lastIndexOf("::")) return null;
  const left = (doubleColon >= 0 ? address.slice(0, doubleColon) : address)
    .split(":").filter(Boolean);
  const right = doubleColon >= 0
    ? address.slice(doubleColon + 2).split(":").filter(Boolean)
    : [];
  const zeroCount = 8 - left.length - right.length;
  if (zeroCount < 0 || (doubleColon < 0 && zeroCount !== 0) ||
      (doubleColon >= 0 && zeroCount < 1)) return null;
  const groups = [...left, ...Array(zeroCount).fill("0"), ...right];
  if (groups.length !== 8 || groups.some(group => !/^[0-9a-f]{1,4}$/.test(group))) return null;

  let value = 0n;
  for (const group of groups) value = (value << 16n) | BigInt(parseInt(group, 16));
  return value;
}

function isPublicIpv6Address(raw: string): boolean {
  const value = ipv6ToBigInt(raw);
  if (value === null) return false;

  // Only global-unicast 2000::/3 is eligible. This excludes unspecified,
  // loopback, mapped IPv4, NAT64, unique-local, link-local and multicast.
  if ((value >> 125n) !== 1n) return false;

  // Exclude special-purpose/documentation/transition ranges within 2000::/3.
  if ((value >> 96n) === 0x20010db8n || // 2001:db8::/32 documentation
      (value >> 112n) === 0x2002n || // 2002::/16 6to4 transition
      (value >> 108n) === 0x3fff0n || // 3fff::/20 documentation
      (value >> 105n) === (0x2001n << 7n)) return false; // 2001::/23 special-purpose
  return true;
}

export function isPublicIpAddress(raw: string): boolean {
  return raw.includes(":") ? isPublicIpv6Address(raw) : isPublicIpv4Address(raw);
}

/**
 * Fail closed if DNS cannot be verified or if any returned address is not
 * globally routable. Query both families so a private AAAA record cannot hide
 * behind a public A record (or vice versa).
 */
export async function resolvesOnlyToPublicAddresses(hostname: string): Promise<boolean> {
  const endpoint = new URL("https://cloudflare-dns.com/dns-query");
  const controller = new AbortController();
  const timeoutId = setTimeout(() => controller.abort(), 3_000);
  try {
    const payloads = await Promise.all(["A", "AAAA", "HTTPS"].map(async type => {
      const query = new URL(endpoint);
      query.searchParams.set("name", hostname);
      query.searchParams.set("type", type);
      const response = await fetch(query, {
        headers: { Accept: "application/dns-json" },
        redirect: "error",
        signal: controller.signal,
      });
      if (!response.ok) throw new Error("DNS lookup failed.");
      return await response.json() as {
        Status?: number;
        Answer?: Array<{ type?: number; data?: string }>;
      };
    }));
    const answers: string[] = [];
    for (const payload of payloads) {
      if (payload.Status !== 0) return false;
      for (const record of payload.Answer ?? []) {
        if (record.type === 65) {
          if (!record.data) return false;
          const hints = [
            ...record.data.matchAll(/\bipv4hint=("[^"]+"|[^\s]+)/gi),
            ...record.data.matchAll(/\bipv6hint=("[^"]+"|[^\s]+)/gi),
          ];
          for (const match of hints) {
            const value = match[1].replace(/^"|"$/g, "");
            const addresses = value.split(",").map(address => address.replace(/^\[|\]$/g, ""));
            if (addresses.length === 0 || addresses.some(address => !isPublicIpAddress(address))) return false;
          }
        } else if (record.type === 1 || record.type === 28) {
          if (!record.data || !isPublicIpAddress(record.data)) return false;
          answers.push(record.data);
        }
      }
    }
    return answers.length > 0;
  } catch {
    return false;
  } finally {
    clearTimeout(timeoutId);
  }
}

export async function installBrowserRequestPolicy(
  page: any,
  resolvePublicHost: (hostname: string) => Promise<boolean> = resolvesOnlyToPublicAddresses,
  allowedDomains?: string[],
): Promise<void> {
  const allowedHostnames = allowedDomains
    ? new Set(allowedDomains.map(host => host.toLowerCase()))
    : null;
  await page.setBypassServiceWorker(true);
  await page.setRequestInterception(true);
  const hostChecks = new Map<string, { expiresAt: number; result: Promise<boolean> }>();
  page.on("request", (request: any) => {
    if (typeof request.isInterceptResolutionHandled === "function" &&
        request.isInterceptResolutionHandled()) return;
    const action = (async () => {
      let target: URL;
      try {
        target = new URL(request.url());
      } catch {
        await request.abort("blockedbyclient");
        return;
      }
      // data: and blob: are local page resources and do not initiate network
      // connections. All actual network requests require HTTPS and public DNS.
      if (target.protocol === "data:" || target.protocol === "blob:") {
        await request.continue();
        return;
      }
      if (!isSafePublicBrowserUrl(target.href) ||
          (allowedHostnames !== null && !allowedHostnames.has(target.hostname.toLowerCase()))) {
        await request.abort("blockedbyclient");
        return;
      }
      let cached = hostChecks.get(target.hostname.toLowerCase());
      if (!cached || cached.expiresAt <= Date.now()) {
        cached = {
          expiresAt: Date.now() + 2_000,
          result: resolvePublicHost(target.hostname).catch(() => false),
        };
        hostChecks.set(target.hostname.toLowerCase(), cached);
      }
      if (await cached.result) await request.continue();
      else await request.abort("blockedbyclient");
    })();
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
