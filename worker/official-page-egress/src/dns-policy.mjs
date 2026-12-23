import dns from "node:dns";

const Resolver = dns.promises.Resolver;
import { isIP } from "node:net";
import { areAllPublicAddresses } from "./ip-policy.mjs";

const NO_RECORD_CODES = new Set(["ENODATA"]);
const configuredServers = (process.env.OFFICIAL_PAGE_EGRESS_DNS_SERVERS || "1.1.1.1,1.0.0.1")
  .split(",").map((value) => value.trim()).filter(Boolean);
export function createEgressResolver() {
  const resolver = new Resolver();
  resolver.setServers(configuredServers);
  return resolver;
}

let defaultResolver;
function getDefaultResolver() {
  if (!defaultResolver) defaultResolver = createEgressResolver();
  return defaultResolver;
}

async function resolveFamily(resolver, hostname, family) {
  const method = family === 4 ? "resolve4" : "resolve6";
  try {
    const answers = await resolver[method](hostname);
    if (!Array.isArray(answers)) throw new Error(`DNS ${method} returned a malformed answer set`);
    return answers.map((address) => ({ address, family }));
  } catch (error) {
    if (NO_RECORD_CODES.has(error?.code)) return [];
    throw new Error(`DNS ${method} failed closed: ${error?.code || "resolver error"}`);
  }
}

/**
 * Resolve both address families and reject the whole RRset if any answer is
 * malformed or non-global. Only ENODATA for one family is treated as absence.
 */
export async function resolveValidatedAddresses(hostname, resolver) {
  const activeResolver = resolver || getDefaultResolver();
  if (typeof hostname !== "string" || hostname.length < 1 || hostname.length > 253 ||
      hostname !== hostname.toLowerCase() || hostname.endsWith(".")) {
    throw new Error("Invalid canonical hostname");
  }
  const [v4, v6] = await Promise.all([
    resolveFamily(activeResolver, hostname, 4),
    resolveFamily(activeResolver, hostname, 6),
  ]);
  const answers = [...v4, ...v6];
  if (answers.length === 0) throw new Error("DNS returned an empty public address set");
  for (const answer of answers) {
    if (typeof answer.address !== "string" || isIP(answer.address) !== answer.family ||
        !areAllPublicAddresses([answer.address])) {
      throw new Error("DNS returned an unsafe or non-public address");
    }
  }
  const unique = new Map();
  for (const answer of answers) unique.set(answer.family + ":" + answer.address, answer);
  return [...unique.values()];
}
