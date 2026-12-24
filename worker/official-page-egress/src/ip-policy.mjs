import { isIP } from "node:net";

const IPV4_DENY = [
  ["0.0.0.0", 8], ["10.0.0.0", 8], ["100.64.0.0", 10], ["127.0.0.0", 8],
  ["169.254.0.0", 16], ["172.16.0.0", 12], ["192.0.0.0", 24],
  ["192.0.2.0", 24], ["192.31.196.0", 24], ["192.52.193.0", 24],
  ["192.88.99.0", 24], ["192.168.0.0", 16], ["192.175.48.0", 24],
  ["198.18.0.0", 15], ["198.51.100.0", 24], ["203.0.113.0", 24],
  ["224.0.0.0", 4], ["240.0.0.0", 4],
].map(([address, prefix]) => ({ network: ipv4ToBigInt(address), mask: prefixMask(32, prefix) }));

function prefixMask(bits, prefix) {
  return ((1n << BigInt(prefix)) - 1n) << BigInt(bits - prefix);
}

function ipv4ToBigInt(value) {
  return value.split(".").reduce((result, octet) => (result << 8n) | BigInt(Number(octet)), 0n);
}

function parseIpv6(value) {
  if (value.includes(".") || value.includes("%")) return null;
  const lower = value.toLowerCase();
  if ((lower.match(/::/g) || []).length > 1) return null;
  const compressed = lower.includes("::");
  const [leftText, rightText = ""] = compressed ? lower.split("::") : [lower, ""];
  const parseSide = (side) => {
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

const IPV6_DENY = [
  ["2001::", 23],       // IETF protocol assignments; conservatively reject sub-allocations
  ["2001:db8::", 32],   // Documentation
  ["2002::", 16],       // 6to4 transition
  ["3fff::", 20],       // Documentation
  ["5f00::", 16],       // SRv6 SIDs; IANA marks not globally reachable
  ["2620:4f:8000::", 48], // Direct Delegation AS112 Service
].map(([address, prefix]) => ({ network: parseIpv6(address), mask: prefixMask(128, prefix) }));

function inRanges(value, ranges) {
  return ranges.some(({ network, mask }) => (value & mask) === network);
}

/**
 * Conservative global-unicast gate based on the IANA special-purpose registries.
 * Whole parent blocks are rejected where the registry has more-specific
 * exceptions; this deliberately sacrifices reachability rather than risk SSRF.
 * Registry snapshot reviewed 2026-12-24; refresh this policy and firewall
 * together whenever IANA changes either registry.
 */
export function isPublicAddress(address) {
  const family = isIP(address);
  if (family === 4) {
    const value = ipv4ToBigInt(address);
    return !inRanges(value, IPV4_DENY);
  }
  if (family === 6) {
    const value = parseIpv6(address);
    if (value === null) return false;
    // Only 2000::/3 global-unicast is eligible. This excludes mapped, ULA,
    // link-local, loopback, unspecified, multicast and NAT64 address space.
    if ((value >> 125n) !== 1n) return false;
    return !inRanges(value, IPV6_DENY);
  }
  return false;
}

export function areAllPublicAddresses(addresses) {
  return Array.isArray(addresses) && addresses.length > 0 &&
    addresses.every((entry) => typeof entry === "string" && isPublicAddress(entry));
}
