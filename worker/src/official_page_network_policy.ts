export type OfficialPageRequest = {
  url(): string;
  continue(): Promise<unknown>;
  abort(errorCode?: string): Promise<unknown>;
};

export type OfficialPagePage = {
  setRequestInterception(enabled: boolean): Promise<void>;
  on(event: "request", listener: (request: OfficialPageRequest) => void): void;
};

/**
 * The Worker egress mode is platform-guarded, not resolver-pinned TLS. Cloudflare's
 * deployed global Fetch enforces connection-time restrictions for private, loopback,
 * link-local, broadcast and internal Cloudflare destinations. DNS preflight adds IANA
 * special-purpose filtering but cannot pin the subsequent Fetch socket to its answer.
 * Keep this opt-in gate false until deployed negative qualification passes.
 */
export function isOfficialPageReaderEgressQualified(value: string | undefined): boolean {
  return value === "true";
}

type AllowedHostnames = string | readonly string[];

/**
 * Conservative public-address gate for DNS answers. Malformed, non-global,
 * and explicitly enumerated special-purpose ranges are rejected. This is a
 * conservative mirror of the resolver service's address policy, not an
 * independent network boundary; the reader remains disabled until live
 * resolver, transport, firewall, and ingress qualification is complete.
 *
 * This is only the address-classification layer: it does not resolve names,
 * pin sockets, or qualify an egress transport.
 */
export function isPublicEgressAddress(value: string): boolean {
  const ipv4 = parseIpv4(value);
  if (ipv4) {
    const [a, b, c] = ipv4;
    if (a === 0 || a === 10 || a === 127 || a >= 224) return false;
    if (a === 100 && b >= 64 && b <= 127) return false;
    if (a === 169 && b === 254) return false;
    if (a === 172 && b >= 16 && b <= 31) return false;
    if (a === 192 && b === 168) return false;
    if (a === 192 && b === 0 && c === 0) return false;
    if (a === 192 && b === 0 && c === 2) return false;
    if (a === 192 && b === 31 && c === 196) return false;
    if (a === 192 && b === 52 && c === 193) return false;
    if (a === 192 && b === 88 && c === 99) return false;
    if (a === 192 && b === 175 && c === 48) return false;
    if (a === 198 && (b === 18 || b === 19)) return false;
    if (a === 198 && b === 51 && c === 100) return false;
    if (a === 203 && b === 0 && c === 113) return false;
    return true;
  }

  const ipv6 = parseIpv6(value);
  if (ipv6 === null) return false;

  // Only global-unicast 2000::/3 is eligible. This automatically rejects
  // unspecified, loopback, mapped, ULA, link-local, multicast and NAT64 space.
  if ((ipv6 >> 125n) !== 1n) return false;

  const first = Number((ipv6 >> 112n) & 0xffffn);
  const second = Number((ipv6 >> 96n) & 0xffffn);
  const third = Number((ipv6 >> 80n) & 0xffffn);
  // Reject IETF protocol assignments (2001::/23), documentation (2001:db8::/32),
  // 6to4 (2002::/16), and documentation prefix 3fff::/20.
  if (first === 0x2001 && second <= 0x01ff) return false;
  if (first === 0x2001 && second === 0x0db8) return false;
  if (first === 0x2002) return false;
  if (first === 0x3fff && second <= 0x0fff) return false;
  // SRv6 SIDs (5f00::/16) are outside the eligible 2000::/3 global-unicast block.
  if (first === 0x5f00) return false;
  // Direct Delegation AS112 Service (2620:4f:8000::/48), globally reachable but special-purpose.
  if (first === 0x2620 && second === 0x004f && third === 0x8000) return false;
  return true;
}

/** A DNS RRset is safe only when it is non-empty and every answer is public. */
export function areAllPublicEgressAddresses(addresses: readonly string[]): boolean {
  return addresses.length > 0 && addresses.every(isPublicEgressAddress);
}

function parseIpv4(value: string): [number, number, number, number] | null {
  const parts = value.split(".");
  if (parts.length !== 4) return null;
  const octets = parts.map((part) => {
    if (!/^(0|[1-9][0-9]{0,2})$/.test(part)) return -1;
    const number = Number(part);
    return number <= 255 ? number : -1;
  });
  if (octets.some((part) => part < 0)) return null;
  return octets as [number, number, number, number];
}

function parseIpv6(value: string): bigint | null {
  if (!value || value.includes("%") || value.includes(".")) return null;
  const lower = value.toLowerCase();
  if ((lower.match(/::/g) || []).length > 1) return null;
  const compressed = lower.includes("::");
  const [leftText, rightText = ""] = compressed ? lower.split("::") : [lower, ""];
  const parseSide = (side: string): number[] | null => {
    if (!side) return [];
    const parts = side.split(":");
    if (parts.some((part) => !/^[0-9a-f]{1,4}$/.test(part))) return null;
    return parts.map((part) => Number.parseInt(part, 16));
  };
  const left = parseSide(leftText);
  const right = parseSide(rightText);
  if (!left || !right) return null;
  const missing = 8 - left.length - right.length;
  if ((!compressed && missing !== 0) || (compressed && missing < 1)) return null;
  const words = [...left, ...Array(compressed ? missing : 0).fill(0), ...right];
  if (words.length !== 8) return null;
  return words.reduce((result, word) => (result << 16n) | BigInt(word), 0n);
}

/** Allow only HTTPS requests to an explicitly enumerated hostname on default TLS port. */
export function isAllowedOfficialPageRequestUrl(value: string, allowedHostnames: AllowedHostnames): boolean {
  try {
    const url = new URL(value);
    const allowed = typeof allowedHostnames === "string" ? [allowedHostnames] : [...allowedHostnames];
    return url.protocol === "https:" &&
      allowed.some((hostname) => url.hostname.toLowerCase() === hostname.toLowerCase()) &&
      !url.username && !url.password &&
      (url.port === "" || url.port === "443");
  } catch {
    return false;
  }
}

/** Install request filtering before the first navigation; failures never widen access. */
export async function installOfficialPageRequestPolicy(
  page: OfficialPagePage,
  allowedHostnames: AllowedHostnames,
): Promise<void> {
  await page.setRequestInterception(true);
  page.on("request", (request) => {
    const action = isAllowedOfficialPageRequestUrl(request.url(), allowedHostnames)
      ? request.continue()
      : request.abort("blockedbyclient");
    void action.catch(() => {
      // A failed interception action must not trigger a permissive retry.
    });
  });
}

/** Browser Run hostname allowlist; this is not an IP-resolution security boundary. */
export function officialPageBrowserGuardrails(allowedHostnames: AllowedHostnames): { allowedDomains: string[] } {
  const allowed = typeof allowedHostnames === "string" ? [allowedHostnames] : [...allowedHostnames];
  return { allowedDomains: allowed.map((hostname) => hostname.toLowerCase()) };
}
