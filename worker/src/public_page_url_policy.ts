/**
 * Request URL policy for pages loaded by the public-source browser reader.
 *
 * Every browser request (navigation, redirect and subresource) must pass this
 * policy before the browser is allowed to issue it. This blocks private IP
 * literals, special-use hostnames, non-HTTPS schemes and nonstandard ports.
 * The browser binding must also retain its platform-level public egress
 * isolation; hostname checks alone cannot prevent a public DNS name from
 * resolving to a private address (DNS rebinding).
 */
const NON_NETWORK_SCHEMES = new Set(["about:", "blob:", "data:"]);
const BLOCKED_SUFFIXES = [
  ".localhost", ".local", ".internal", ".test", ".invalid", ".example",
  ".onion", ".home.arpa", ".lan", ".corp",
];

export function isAllowedPublicPageRequestUrl(value: string): boolean {
  let target: URL;
  try {
    target = new URL(value);
  } catch {
    return false;
  }

  if (NON_NETWORK_SCHEMES.has(target.protocol.toLowerCase())) return true;
  if (target.protocol !== "https:" || target.username || target.password) return false;
  if (target.port !== "" && target.port !== "443") return false;

  const host = target.hostname.toLowerCase().replace(/\.$/, "");
  if (!host || !host.includes(".") || host.length > 253) return false;
  if (host.includes(":") || host.startsWith("[") || host.endsWith("]")) return false;
  if (/^\d{1,3}(?:\.\d{1,3}){3}$/.test(host)) return false;
  if (BLOCKED_SUFFIXES.some((suffix) => host === suffix.slice(1) || host.endsWith(suffix))) return false;
  if (host === "localhost" || host === "metadata" || host === "metadata.google.internal") return false;

  const labels = host.split(".");
  if (labels.some((label) => !label || label.length > 63 || !/^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?$/i.test(label))) {
    return false;
  }
  return true;
}
