import {
  appendFileSync, existsSync, readFileSync, renameSync, unlinkSync, writeFileSync,
} from "node:fs";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";

const API_ROOT = "https://api.cloudflare.com/client/v4";
const ACCOUNT_PATTERN = /^[a-f0-9]{32}$/i;
const WORKER_PREFIX = "jarvis-official-page-egress-staging-";
const REQUIRED_PERMISSIONS = [
  { label: "Cloudflare Tunnel creation", alternatives: ["Cloudflare Tunnel Write", "Cloudflare One Connectors Write", "Cloudflare One Connector: cloudflared Write"] },
  { label: "Workers VPC Service creation", alternatives: ["Connectivity Directory Admin"] },
  { label: "mTLS certificate upload", alternatives: ["Account: SSL and Certificates Write"] },
  { label: "staging Worker deployment and deletion", alternatives: ["Workers Scripts Write", "Workers Admin", "Workers Editor", "Individual Workers Admin", "Individual Workers Editor"] },
  { label: "read-only inspection of the staging account API token policy", alternatives: ["Account API Tokens Read"] },
];

function envConfig(env = process.env, requireApiToken = true) {
  const accountId = env.CLOUDFLARE_ACCOUNT_ID;
  const token = env.CLOUDFLARE_API_TOKEN;
  const runId = env.GITHUB_RUN_ID;
  const attempt = env.GITHUB_RUN_ATTEMPT;
  const workerName = env.JARVIS_STAGING_WORKER_NAME;
  if (!ACCOUNT_PATTERN.test(String(accountId || "")) ||
      (requireApiToken && (typeof token !== "string" || token.length < 20)) ||
      !/^[0-9]{1,20}$/.test(String(runId || "")) || !/^[0-9]{1,3}$/.test(String(attempt || "")) ||
      typeof workerName !== "string" || !new RegExp("^" + WORKER_PREFIX + "[0-9]{1,20}-[0-9]{1,3}$").test(workerName)) {
    throw new Error("Cloudflare staging environment is missing a valid account, token, run ID, or unique Worker name");
  }
  const suffix = runId + "-" + attempt;
  return {
    accountId,
    productionAccountId: env.JARVIS_PRODUCTION_CLOUDFLARE_ACCOUNT_ID || "",
    token: token || "",
    workerName,
    tunnelName: "jarvis-egress-staging-tunnel-" + suffix,
    serviceName: "jarvis-egress-staging-vpc-" + suffix,
    originCaName: "jarvis-egress-staging-origin-ca-" + suffix,
    clientCertName: "jarvis-egress-staging-client-cert-" + suffix,
    stateFile: resolve(env.JARVIS_EGRESS_STATE_FILE || "/tmp/jarvis-egress-staging-state.json"),
    certDir: resolve(env.JARVIS_EGRESS_CERT_DIR || "/tmp/jarvis-egress-staging-certs"),
    tunnelTokenFile: resolve(env.JARVIS_TUNNEL_TOKEN_FILE || "/tmp/jarvis-egress-staging-tunnel.token"),
    bearerFile: resolve(env.JARVIS_STAGING_BEARER_FILE || "/tmp/jarvis-egress-staging-bearer"),
  };
}

export function resolveAccountPermissionIds(availableGroups, names) {
  if (!Array.isArray(availableGroups) || !Array.isArray(names)) {
    throw new Error("Cloudflare permission group catalogue is invalid");
  }
  const resolved = new Map();
  for (const name of new Set(names)) {
    const matches = availableGroups.filter((group) =>
      group?.name === name &&
      typeof group.id === "string" &&
      /^[a-f0-9]{32}$/i.test(group.id) &&
      group.is_selectable !== false &&
      Array.isArray(group.scopes) &&
      group.scopes.includes("com.cloudflare.api.account"));
    const ids = [...new Set(matches.map((group) => group.id))];
    if (ids.length > 1 || matches.length > 1) {
      throw new Error("Cloudflare account permission group is ambiguous: " + name);
    }
    if (matches.length === 1 && matches[0].is_selectable === true) {
      resolved.set(name, matches[0].id);
    }
  }
  return resolved;
}

export function selectRequiredPermissionIds(requirements, permissionIds) {
  if (!Array.isArray(requirements) || requirements.length < 1 ||
      !(permissionIds instanceof Map)) {
    throw new Error("Required Cloudflare permission selection is invalid");
  }
  const selected = [];
  for (const requirement of requirements) {
    if (!requirement || typeof requirement.label !== "string" ||
        !Array.isArray(requirement.alternatives) || requirement.alternatives.length < 1) {
      throw new Error("Required Cloudflare permission definition is invalid");
    }
    const name = requirement.alternatives.find((candidate) =>
      typeof candidate === "string" && typeof permissionIds.get(candidate) === "string");
    if (!name) {
      throw new Error("Cloudflare staging token is missing a selectable account permission for " +
        requirement.label + " [" + requirement.alternatives.join(" OR ") + "]");
    }
    selected.push({ label: requirement.label, name, id: permissionIds.get(name) });
  }
  return selected;
}

export async function loadAccountPermissionGroupIds(config, names, fetchImpl = fetch, tokenType = "user") {
  if (!Array.isArray(names) || names.length < 1 || names.length > 64 ||
      typeof fetchImpl !== "function" || !["user", "account"].includes(tokenType) ||
      names.some((name) => typeof name !== "string" || !name.trim())) {
    throw new Error("Cloudflare permission group lookup is invalid");
  }
  const uniqueNames = [...new Set(names)];
  const endpoint = tokenType === "account"
    ? accountPath(config, "/tokens/permission_groups")
    : "/user/tokens/permission_groups";
  const groups = await Promise.all(uniqueNames.map((name) => {
    const query = new URLSearchParams({
      scope: "com.cloudflare.api.account",
      name,
    });
    return cloudflareApi(config, "GET", endpoint + "?" + query, undefined, fetchImpl);
  }));
  if (groups.some((items) => !Array.isArray(items))) {
    throw new Error("Cloudflare permission group lookup returned an invalid response");
  }
  return resolveAccountPermissionIds(groups.flat(), uniqueNames);
}

export async function inspectCloudflareApiToken(config, fetchImpl = fetch) {
  if (typeof fetchImpl !== "function") throw new Error("Cloudflare token inspection transport is invalid");
  const preferred = config.token.startsWith("cfat_") ? "account"
    : config.token.startsWith("cfut_") ? "user" : null;
  const candidates = preferred ? [preferred] : ["user", "account"];
  const failures = [];
  for (const tokenType of candidates) {
    const verifyPath = tokenType === "account"
      ? accountPath(config, "/tokens/verify")
      : "/user/tokens/verify";
    let verified;
    try {
      verified = await cloudflareApi(config, "GET", verifyPath, undefined, fetchImpl);
    } catch {
      failures.push(tokenType + " token verification failed");
      continue;
    }
    if (verified?.status !== "active" || typeof verified.id !== "string" ||
        !/^[a-f0-9]{32}$/i.test(verified.id)) {
      failures.push(tokenType + " token is not active");
      continue;
    }
    const detailsPath = tokenType === "account"
      ? accountPath(config, "/tokens/" + encodeURIComponent(verified.id))
      : "/user/tokens/" + encodeURIComponent(verified.id);
    let details;
    try {
      details = await cloudflareApi(config, "GET", detailsPath, undefined, fetchImpl);
    } catch {
      const access = tokenType === "account"
        ? "Account API Tokens Read or Account API Tokens Write"
        : "API Tokens Read or API Tokens Write";
      throw new Error("Permission preflight cannot inspect this " + tokenType +
        " token's policy; grant " + access + ", then retry");
    }
    if (!Array.isArray(details?.policies)) {
      const access = tokenType === "account"
        ? "Account API Tokens Read or Account API Tokens Write"
        : "API Tokens Read or API Tokens Write";
      throw new Error("Cloudflare " + tokenType + " token policy details are unavailable; grant " + access);
    }
    return { tokenType, tokenId: verified.id, policies: details.policies };
  }
  throw new Error("Cloudflare API token must be an active User API Token or Account API Token. " +
    failures.join("; "));
}

export function validateStagingAccountIsolation(stagingAccountId, productionAccountId) {
  if (!ACCOUNT_PATTERN.test(String(stagingAccountId || "")) ||
      !ACCOUNT_PATTERN.test(String(productionAccountId || ""))) {
    throw new Error("Separate staging and production Cloudflare account IDs must both be configured");
  }
  if (stagingAccountId.toLowerCase() === productionAccountId.toLowerCase()) {
    throw new Error("Refusing to use the production Cloudflare account for ephemeral staging");
  }
  return true;
}

export function validateAccountOwnedTokenPolicyScope(policies, stagingAccountId, allowedPermissionIds) {
  if (!Array.isArray(policies) || !Array.isArray(allowedPermissionIds) ||
      allowedPermissionIds.length < 1 || allowedPermissionIds.some((id) => typeof id !== "string")) {
    throw new Error("Cloudflare account token policy scope is invalid");
  }
  const stagingResource = "com.cloudflare.api.account." + stagingAccountId;
  const allowed = new Set(allowedPermissionIds);
  const allowPolicies = policies.filter((policy) => policy?.effect === "allow");
  if (allowPolicies.length < 1) throw new Error("Cloudflare staging token has no explicit allow policy");
  for (const policy of allowPolicies) {
    const resources = policy?.resources || {};
    const keys = Object.keys(resources);
    const groups = policy?.permission_groups;
    if (keys.length !== 1 || keys[0] !== stagingResource || resources[stagingResource] !== "*" ||
        !Array.isArray(groups) || groups.length < 1 ||
        groups.some((group) => typeof group?.id !== "string" || !allowed.has(group.id))) {
      throw new Error("Cloudflare staging token grants an unapproved account, resource, or permission scope");
    }
  }
  return true;
}

export function hasAccountPermission(policies, alternatives, accountId) {
  const accountResource = "com.cloudflare.api.account." + accountId;
  const applies = (policy, includeAllAccounts) => {
    const resources = policy?.resources || {};
    const scoped = resources[accountResource] === "*" ||
      (includeAllAccounts && resources["com.cloudflare.api.account.*"] === "*");
    return scoped &&
      alternatives.some((id) => (policy.permission_groups || []).some((group) => group?.id === id));
  };
  // Cloudflare evaluates explicit DENY policies before explicit ALLOW policies.
  // A deny scoped to every account overrides an otherwise account-specific allow.
  if (Array.isArray(policies) && policies.some((policy) =>
    policy?.effect === "deny" && applies(policy, true))) {
    return false;
  }
  return Array.isArray(policies) && policies.some((policy) =>
    policy?.effect === "allow" && applies(policy, false));
}

export function buildVPCServicePayload({ name, tunnelId, originCaId, clientCertificateId }) {
  if (![name, tunnelId, originCaId, clientCertificateId].every((value) => typeof value === "string" && value.length > 0)) {
    throw new Error("VPC Service configuration requires exact resource names and IDs");
  }
  return {
    name,
    type: "http",
    host: { hostname: "localhost", resolver_network: { tunnel_id: tunnelId } },
    https_port: 8787,
    tls_settings: {
      cert_verification_mode: "verify_full",
      certificate_authority: originCaId,
      client_certificate: clientCertificateId,
    },
  };
}

export function verifyVPCServiceConfiguration(actual, expected) {
  return Boolean(actual &&
    actual.name === expected.name &&
    actual.type === "http" &&
    actual.host?.hostname === "localhost" &&
    actual.host?.resolver_network?.tunnel_id === expected.tunnelId &&
    actual.https_port === 8787 &&
    actual.http_port == null &&
    actual.tls_settings?.cert_verification_mode === "verify_full" &&
    actual.tls_settings?.certificate_authority === expected.originCaId &&
    actual.tls_settings?.client_certificate === expected.clientCertificateId);
}

function output(name, value, env = process.env) {
  if (typeof env.GITHUB_OUTPUT === "string" && env.GITHUB_OUTPUT.length > 0) {
    if (/[\r\n]/.test(String(value))) throw new Error("Invalid GitHub output value");
    appendFileSync(env.GITHUB_OUTPUT, name + "=" + value + "\n", { mode: 0o600 });
  }
  if (typeof env.GITHUB_ENV === "string" && env.GITHUB_ENV.length > 0) {
    if (/[\r\n]/.test(String(value))) throw new Error("Invalid GitHub environment value");
    appendFileSync(env.GITHUB_ENV, name.toUpperCase() + "=" + value + "\n", { mode: 0o600 });
  }
}

function saveState(config, state) {
  const temporary = config.stateFile + ".tmp";
  writeFileSync(temporary, JSON.stringify(state), { encoding: "utf8", mode: 0o600 });
  renameSync(temporary, config.stateFile);
}

function readState(config) {
  if (!existsSync(config.stateFile)) return {};
  const state = JSON.parse(readFileSync(config.stateFile, "utf8"));
  if (!state || typeof state !== "object" || Array.isArray(state)) throw new Error("Staging resource state is invalid");
  return state;
}

async function cloudflareApi(config, method, path, body, fetchImpl = fetch) {
  const response = await fetchImpl(API_ROOT + path, {
    method,
    headers: { authorization: "Bearer " + config.token, "content-type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
    redirect: "error",
    signal: AbortSignal.timeout(20_000),
  });
  let payload;
  try { payload = await response.json(); }
  catch { throw new Error("Cloudflare API returned a non-JSON response for " + method + " " + path); }
  if (!response.ok || payload?.success !== true) {
    const codes = Array.isArray(payload?.errors) ? payload.errors.map((item) => item.code).filter(Number.isInteger).join(",") : "";
    throw new Error("Cloudflare API " + method + " " + path + " failed (HTTP " + response.status + (codes ? ", codes " + codes : "") + ")");
  }
  return payload.result;
}

function accountPath(config, suffix) {
  return "/accounts/" + config.accountId + suffix;
}

export async function listAllPages(config, path, {
  perPage,
  maxPages = 100,
  fetchImpl = fetch,
} = {}) {
  if (!Number.isInteger(perPage) || perPage < 1 || perPage > 1000 ||
      !Number.isInteger(maxPages) || maxPages < 1 || maxPages > 1000 ||
      typeof fetchImpl !== "function") {
    throw new Error("Cloudflare pagination configuration is invalid");
  }
  const base = new URL(API_ROOT + path);
  const apiOrigin = new URL(API_ROOT);
  if (base.origin !== apiOrigin.origin || !base.pathname.startsWith(apiOrigin.pathname + "/")) {
    throw new Error("Cloudflare API pagination URL is outside the approved API root");
  }
  const items = [];
  for (let page = 1; page <= maxPages; page++) {
    const url = new URL(base.href);
    url.searchParams.set("page", String(page));
    url.searchParams.set("per_page", String(perPage));
    const requestPath = url.pathname.slice(apiOrigin.pathname.length) + url.search;
    const result = await cloudflareApi(config, "GET", requestPath, undefined, fetchImpl);
    if (!Array.isArray(result) || result.length > perPage) {
      throw new Error("Cloudflare API returned an invalid paginated resource list");
    }
    items.push(...result);
    if (result.length < perPage) return items;
  }
  throw new Error("Cloudflare API pagination exceeded the configured safety limit");
}

export async function listResources(config, fetchImpl = fetch) {
  const [tunnels, certificates, services, workers] = await Promise.all([
    listAllPages(config, accountPath(config, "/cfd_tunnel?is_deleted=false"), { perPage: 1000, fetchImpl }),
    listAllPages(config, accountPath(config, "/mtls_certificates"), { perPage: 1000, fetchImpl }),
    listAllPages(config, accountPath(config, "/connectivity/directory/services"), { perPage: 1000, fetchImpl }),
    listAllPages(config, accountPath(config, "/workers/workers?order_by=created_on&order=desc"), { perPage: 100, fetchImpl }),
  ]);
  return { tunnels, certificates, services, workers };
}

export function findRemainingStagingResources(resources, config) {
  if (!resources || !Array.isArray(resources.workers) ||
      !Array.isArray(resources.services) || !Array.isArray(resources.tunnels) ||
      !Array.isArray(resources.certificates) || !config ||
      [config.workerName, config.serviceName, config.tunnelName, config.originCaName, config.clientCertName]
        .some((value) => typeof value !== "string" || value.length < 1)) {
    throw new Error("Staging cleanup inventory or expected identities are invalid");
  }
  const remaining = [];
  if (resources.workers.some((item) => item?.name === config.workerName)) remaining.push("Worker");
  if (resources.services.some((item) => item?.name === config.serviceName)) remaining.push("VPC Service");
  if (resources.tunnels.some((item) => item?.name === config.tunnelName)) remaining.push("Cloudflare Tunnel");
  if (resources.certificates.some((item) => item?.name === config.originCaName)) {
    remaining.push("origin CA certificate");
  }
  if (resources.certificates.some((item) => item?.name === config.clientCertName)) {
    remaining.push("mTLS client certificate");
  }
  return remaining;
}

export async function verifyNoStagingResources(config, fetchImpl = fetch, {
  maxAttempts = 3,
  retryDelayMs = 2_000,
} = {}) {
  if (!Number.isInteger(maxAttempts) || maxAttempts < 1 || maxAttempts > 5 ||
      !Number.isSafeInteger(retryDelayMs) || retryDelayMs < 0 || retryDelayMs > 10_000 ||
      typeof fetchImpl !== "function") {
    throw new Error("Staging cleanup verification retry policy is invalid");
  }
  let remaining = [];
  for (let attempt = 0; attempt < maxAttempts; attempt++) {
    const inventory = await listResources(config, fetchImpl);
    remaining = findRemainingStagingResources(inventory, config);
    if (remaining.length === 0) {
      console.log("Staging cleanup inventory verified: no run-scoped Worker, VPC Service, Tunnel, or certificate remains");
      return;
    }
    if (attempt + 1 < maxAttempts && retryDelayMs > 0) {
      await new Promise((resolve) => setTimeout(resolve, retryDelayMs));
    }
  }
  throw new Error("Staging cleanup verification found remaining resources: " + remaining.join(", "));
}

async function preflight(config) {
  validateStagingAccountIsolation(config.accountId, config.productionAccountId);
  const token = await inspectCloudflareApiToken(config);
  if (token.tokenType !== "account") {
    throw new Error("Staging must use a dedicated Cloudflare Account API Token, not a user-owned token");
  }
  const permissionNames = [...new Set(REQUIRED_PERMISSIONS.flatMap((item) => item.alternatives))];
  const permissionIds = await loadAccountPermissionGroupIds(config, permissionNames, fetch, token.tokenType);
  // Select only the first (narrowest) available permission for each required capability.
  // Do not allow a token to carry all broader fallback roles merely because they are
  // listed as alternatives for compatibility with different account configurations.
  const selectedPermissions = selectRequiredPermissionIds(REQUIRED_PERMISSIONS, permissionIds);
  const allowedPermissionIds = [...new Set(selectedPermissions.map((item) => item.id))];
  validateAccountOwnedTokenPolicyScope(token.policies, config.accountId, allowedPermissionIds);
  const missing = REQUIRED_PERMISSIONS
    .filter((item) => !hasAccountPermission(
      token.policies,
      selectedPermissions.filter((selected) => selected.label === item.label).map((selected) => selected.id),
      config.accountId,
    ))
    .map((item) => item.label);
  if (missing.length) throw new Error("Cloudflare staging token is missing exact account-scoped permissions: " + missing.join("; "));

  const existing = await listResources(config);
  const collision = [
    existing.tunnels.some((item) => item.name === config.tunnelName),
    existing.certificates.some((item) => item.name === config.originCaName || item.name === config.clientCertName),
    existing.services.some((item) => item.name === config.serviceName),
    existing.workers.some((item) => item.name === config.workerName),
  ].some(Boolean);
  if (collision) throw new Error("A resource with this exact staging run name already exists; refusing to overwrite it");
  return { tokenId: token.tokenId, tokenType: token.tokenType, permissions: REQUIRED_PERMISSIONS.map((item) => item.label) };
}

async function createResources(config, env = process.env) {
  const originCa = readFileSync(resolve(config.certDir, "origin-ca.crt"), "utf8");
  const clientCert = readFileSync(resolve(config.certDir, "client.crt"), "utf8");
  const clientKey = readFileSync(resolve(config.certDir, "client.key"), "utf8");
  const state = {
    workerName: config.workerName,
    tunnelName: config.tunnelName,
    serviceName: config.serviceName,
    originCaName: config.originCaName,
    clientCertName: config.clientCertName,
  };
  saveState(config, state);

  const tunnel = await cloudflareApi(config, "POST", accountPath(config, "/cfd_tunnel"), {
    name: config.tunnelName, config_src: "cloudflare",
  });
  if (typeof tunnel?.id !== "string") throw new Error("Cloudflare did not return the staging Tunnel ID");
  state.tunnelId = tunnel.id;
  state.tunnelName = config.tunnelName;
  saveState(config, state);

  const tunnelToken = await cloudflareApi(config, "GET", accountPath(config, "/cfd_tunnel/" + encodeURIComponent(tunnel.id) + "/token"));
  if (typeof tunnelToken !== "string" || tunnelToken.length < 100) throw new Error("Cloudflare returned an invalid Tunnel token");
  writeFileSync(config.tunnelTokenFile, tunnelToken, { encoding: "utf8", mode: 0o600 });

  const ca = await cloudflareApi(config, "POST", accountPath(config, "/mtls_certificates"), {
    name: config.originCaName, ca: true, certificates: originCa,
  });
  if (typeof ca?.id !== "string") throw new Error("Cloudflare did not return the origin CA certificate ID");
  state.originCaId = ca.id;
  state.originCaName = config.originCaName;
  saveState(config, state);

  const client = await cloudflareApi(config, "POST", accountPath(config, "/mtls_certificates"), {
    name: config.clientCertName, ca: false, certificates: clientCert, private_key: clientKey,
  });
  if (typeof client?.id !== "string") throw new Error("Cloudflare did not return the mTLS client certificate ID");
  state.clientCertificateId = client.id;
  state.clientCertName = config.clientCertName;
  saveState(config, state);

  const payload = buildVPCServicePayload({
    name: config.serviceName, tunnelId: tunnel.id, originCaId: ca.id, clientCertificateId: client.id,
  });
  const service = await cloudflareApi(config, "POST", accountPath(config, "/connectivity/directory/services"), payload);
  const serviceId = service?.service_id || service?.id;
  if (typeof serviceId !== "string") throw new Error("Cloudflare did not return the VPC Service ID");
  state.serviceId = serviceId;
  state.serviceName = config.serviceName;
  saveState(config, state);

  const actual = await cloudflareApi(config, "GET", accountPath(config, "/connectivity/directory/services/" + encodeURIComponent(serviceId)));
  const expected = { name: config.serviceName, tunnelId: tunnel.id, originCaId: ca.id, clientCertificateId: client.id };
  if (!verifyVPCServiceConfiguration(actual, expected)) {
    throw new Error("Cloudflare VPC Service does not match the required verify_full+mTLS configuration");
  }
  output("vpc_service_id", serviceId, env);
  output("tunnel_id", tunnel.id, env);
  return state;
}

async function getWorker(config, env = process.env) {
  const state = readState(config);
  const workers = await listAllPages(config, accountPath(config, "/workers/workers?order_by=created_on&order=desc"), { perPage: 100 });
  const worker = workers.find((item) => item.name === config.workerName);
  if (!worker || typeof worker.id !== "string" || !/^[a-f0-9]{32}$/i.test(worker.id)) {
    throw new Error("The deployed staging Worker ID was not found");
  }
  state.workerId = worker.id;
  saveState(config, state);
  output("worker_id", worker.id, env);
  return worker;
}

export function validateStagingWorkerUrl(worker) {
  const value = worker?.subdomain?.url;
  if (worker?.subdomain?.enabled !== true || worker?.subdomain?.previews_enabled !== false || typeof value !== "string") {
    throw new Error("The staging Worker has no enabled, explicitly preview-disabled workers.dev URL");
  }
  const url = new URL(value);
  if (url.protocol !== "https:" || !url.hostname.endsWith(".workers.dev") ||
      url.username || url.password || url.port !== "" || url.pathname !== "/" ||
      url.search !== "" || url.hash !== "") {
    throw new Error("Cloudflare returned an unexpected staging Worker URL");
  }
  return url.origin;
}

async function getWorkerUrl(config, env = process.env) {
  const worker = await getWorker(config, env);
  const value = validateStagingWorkerUrl(worker);
  output("worker_url", value, env);
  return value;
}

async function waitForTunnel(config) {
  const state = readState(config);
  if (!state.tunnelId) throw new Error("Staging Tunnel ID is missing");
  const deadline = Date.now() + 90_000;
  while (Date.now() < deadline) {
    const tunnel = await cloudflareApi(config, "GET", accountPath(config, "/cfd_tunnel/" + encodeURIComponent(state.tunnelId)));
    if (tunnel?.status === "healthy") return tunnel;
    await new Promise((resolve) => setTimeout(resolve, 3_000));
  }
  throw new Error("Staging Cloudflare Tunnel did not become healthy within 90 seconds");
}

async function qualify(config, env = process.env) {
  const workerUrl = env.JARVIS_STAGING_WORKER_URL;
  let parsedWorkerUrl;
  try { parsedWorkerUrl = new URL(workerUrl); } catch { throw new Error("A verified staging workers.dev URL is required"); }
  if (parsedWorkerUrl.protocol !== "https:" || !parsedWorkerUrl.hostname.endsWith(".workers.dev") ||
      parsedWorkerUrl.username || parsedWorkerUrl.password || parsedWorkerUrl.port !== "" ||
      parsedWorkerUrl.pathname !== "/" || parsedWorkerUrl.search !== "" || parsedWorkerUrl.hash !== "") {
    throw new Error("A verified staging workers.dev origin is required");
  }
  const bearer = readFileSync(config.bearerFile, "utf8").trim();
  if (bearer.length < 32 || bearer.length > 256) throw new Error("Staging bearer secret is invalid");
  const cases = [
    ["public-html", 200],
    ["private-ipv4", 400],
    ["private-hostname", 400],
    ["plaintext-http", 400],
    ["nonstandard-port", 400],
    ["private-ipv6-loopback", 400],
    ["private-ipv6-linklocal", 400],
    ["private-ipv6-ula", 400],
    ["documentation-ipv6", 400],
    ["ipv4-mapped-ipv6", 400],
    ["shared-ipv4", 400],
    ["documentation-ipv4", 400],
    ["multicast-ipv4", 400],
    ["limited-broadcast-ipv4", 400],
    ["reserved-hostname", 400],
    ["invalid-oidc-signature", 401],
  ];
  for (const [name, expectedStatus] of cases) {
    const response = await fetch(new URL("/qualify/read", workerUrl), {
      method: "POST",
      headers: { authorization: "Bearer " + bearer, "content-type": "application/json" },
      body: JSON.stringify({ case: name }),
      redirect: "error",
      signal: AbortSignal.timeout(30_000),
    });
    if (response.status !== 200 || new URL(response.url).origin !== parsedWorkerUrl.origin) {
      throw new Error("Live staging qualification returned an unexpected response origin or status");
    }
    const result = await readBoundedJsonResponse(response);
    if (!response.ok || result?.passed !== true || result?.testCase !== name ||
        result?.expectedStatus !== expectedStatus || result?.upstreamStatus !== expectedStatus) {
      throw new Error("Live staging qualification failed for case " + name);
    }
    if (name === "public-html") {
      const finalUrl = new URL(result.finalUrl);
      if (finalUrl.hostname !== "developers.cloudflare.com" || finalUrl.protocol !== "https:" ||
          !["text/html", "application/xhtml+xml", "text/plain"].includes(result.contentType)) {
        throw new Error("Live positive qualification returned an unexpected final URL or media type");
      }
    }
    console.log("Live staging qualification passed: " + name);
  }
}

export function verifyStagingResourceIdentity(resource, {
  id,
  name,
  idField = "id",
  additionalCheck,
} = {}) {
  if (!resource || typeof id !== "string" || !id ||
      typeof name !== "string" || !name ||
      typeof idField !== "string" || !idField ||
      resource[idField] !== id || resource.name !== name ||
      (additionalCheck !== undefined &&
        (typeof additionalCheck !== "function" || additionalCheck(resource) !== true))) {
    throw new Error("Cloudflare resource identity does not match the exact JARVIS staging resource");
  }
  return true;
}

async function deleteVerifiedResource(config, {
  id,
  name,
  label,
  getPath,
  deletePath,
  idField = "id",
  additionalCheck,
}) {
  let resource;
  try {
    resource = await cloudflareApi(config, "GET", getPath);
  } catch (error) {
    if (String(error?.message || "").includes("HTTP 404")) {
      console.log("Staging resource already absent: " + label);
      return;
    }
    throw error;
  }
  verifyStagingResourceIdentity(resource, { id, name, idField, additionalCheck });
  await deleteIfPresent(config, "DELETE", deletePath, label);
}

export async function readBoundedJsonResponse(response, maxBytes = 16 * 1024) {
  if (!response || !Number.isSafeInteger(maxBytes) || maxBytes < 1 ||
      !response.headers || typeof response.headers.get !== "function" ||
      !response.body || typeof response.body.getReader !== "function") {
    throw new Error("Staging qualification response is invalid");
  }
  const contentType = response.headers.get("content-type") || "";
  if (!/^application\/json(?:\s*;|\s*$)/i.test(contentType)) {
    throw new Error("Staging qualification returned an unexpected content type");
  }
  const declaredLength = response.headers.get("content-length");
  if (declaredLength !== null &&
      (!/^[0-9]+$/.test(declaredLength) || Number(declaredLength) > maxBytes)) {
    throw new Error("Staging qualification response exceeds the size limit");
  }
  const reader = response.body.getReader();
  const chunks = [];
  let total = 0;
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      total += value.byteLength;
      if (total > maxBytes) {
        await reader.cancel();
        throw new Error("Staging qualification response exceeds the size limit");
      }
      chunks.push(value);
    }
  } finally {
    reader.releaseLock();
  }
  const bytes = new Uint8Array(total);
  let offset = 0;
  for (const chunk of chunks) {
    bytes.set(chunk, offset);
    offset += chunk.byteLength;
  }
  try {
    return JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(bytes));
  } catch {
    throw new Error("Staging qualification returned invalid JSON");
  }
}


export function removeSensitiveStagingCredentialFiles(config, unlinkFile = unlinkSync) {
  if (!config || typeof config !== "object" || typeof unlinkFile !== "function") {
    throw new Error("Staging credential cleanup arguments are invalid");
  }
  const failures = [];
  const recoveryStatePath = typeof config.stateFile === "string"
    ? resolve(config.stateFile)
    : null;
  for (const [file, label] of [
    [config.tunnelTokenFile, "Tunnel token"],
    [config.bearerFile, "staging bearer"],
  ]) {
    if (typeof file !== "string" || file.length === 0) {
      failures.push("staging " + label + " file path is invalid");
      continue;
    }
    if (recoveryStatePath !== null && resolve(file) === recoveryStatePath) {
      failures.push("staging " + label + " path aliases the ID-only recovery state file");
      continue;
    }
    try { unlinkFile(file); }
    catch (error) {
      if (error?.code !== "ENOENT") failures.push("could not remove sensitive " + label + " file");
    }
  }
  return failures;
}

async function cleanup(config) {
  const errors = [];
  try {
    const state = readState(config);
    const safeList = async (path, label, perPage) => {
      try {
        return await listAllPages(config, accountPath(config, path), { perPage });
      } catch {
        errors.push("could not list " + label + " during cleanup");
        return [];
      }
    };
    const attemptDelete = async (label, action) => {
      try { await action(); }
      catch { errors.push(label + " deletion failed or resource identity could not be verified"); }
    };

    const workers = state.workerId ? [] : await safeList("/workers/workers?order_by=created_on&order=desc", "Workers", 100);
    const worker = workers.find((item) => item.name === config.workerName);
    const workerId = state.workerId || worker?.id;
    if (workerId) {
      await attemptDelete("staging Worker", () => deleteVerifiedResource(config, {
        id: workerId,
        name: config.workerName,
        label: "staging Worker",
        getPath: accountPath(config, "/workers/workers/" + encodeURIComponent(workerId)),
        deletePath: accountPath(config, "/workers/workers/" + encodeURIComponent(workerId)),
      }));
    }

    const services = state.serviceId ? [] : await safeList("/connectivity/directory/services", "VPC Services", 1000);
    const service = services.find((item) => item.name === config.serviceName);
    const serviceId = state.serviceId || service?.service_id || service?.id;
    if (serviceId) {
      await attemptDelete("VPC Service", () => deleteVerifiedResource(config, {
        id: serviceId,
        idField: "service_id",
        name: config.serviceName,
        label: "VPC Service",
        getPath: accountPath(config, "/connectivity/directory/services/" + encodeURIComponent(serviceId)),
        deletePath: accountPath(config, "/connectivity/directory/services/" + encodeURIComponent(serviceId)),
        additionalCheck: (resource) =>
          resource.type === "http" &&
          resource.host?.hostname === "localhost" &&
          resource.host?.resolver_network?.tunnel_id === state.tunnelId &&
          resource.https_port === 8787 &&
          resource.tls_settings?.cert_verification_mode === "verify_full" &&
          resource.tls_settings?.certificate_authority === state.originCaId &&
          resource.tls_settings?.client_certificate === state.clientCertificateId,
      }));
    }

    const certificates = (state.clientCertificateId && state.originCaId)
      ? [] : await safeList("/mtls_certificates", "mTLS certificates", 1000);
    const clientId = state.clientCertificateId || certificates.find((item) => item.name === config.clientCertName)?.id;
    const caId = state.originCaId || certificates.find((item) => item.name === config.originCaName)?.id;
    for (const [id, name, label, isCa] of [
      [clientId, config.clientCertName, "mTLS client certificate", false],
      [caId, config.originCaName, "origin CA certificate", true],
    ]) {
      if (id) {
        await attemptDelete(label, () => deleteVerifiedResource(config, {
          id,
          name,
          label,
          getPath: accountPath(config, "/mtls_certificates/" + encodeURIComponent(id)),
          deletePath: accountPath(config, "/mtls_certificates/" + encodeURIComponent(id)),
          additionalCheck: (resource) => resource.ca === isCa && resource.type === "custom",
        }));
      }
    }

    const tunnels = state.tunnelId ? [] : await safeList("/cfd_tunnel?is_deleted=false", "Tunnels", 1000);
    const tunnel = tunnels.find((item) => item.name === config.tunnelName);
    const tunnelId = state.tunnelId || tunnel?.id;
    if (tunnelId) {
      await attemptDelete("Cloudflare Tunnel", () => deleteVerifiedResource(config, {
        id: tunnelId,
        name: config.tunnelName,
        label: "Cloudflare Tunnel",
        getPath: accountPath(config, "/cfd_tunnel/" + encodeURIComponent(tunnelId)),
        deletePath: accountPath(config, "/cfd_tunnel/" + encodeURIComponent(tunnelId)),
        additionalCheck: (resource) => resource.config_src === "cloudflare" && resource.tun_type === "cfd_tunnel",
      }));
    }

    try {
      await verifyNoStagingResources(config);
    } catch (error) {
      errors.push(error instanceof Error ? error.message : "post-cleanup resource inventory verification failed");
    }
  } catch (error) {
    errors.push(error instanceof Error ? error.message : "staging cleanup failed unexpectedly");
  }

  // Secret-bearing files are disposable and must be removed even when Cloudflare
  // deletion or inventory verification fails. Only the ID-only recovery state remains.
  errors.push(...removeSensitiveStagingCredentialFiles(config));
  if (errors.length) throw new Error("Ephemeral staging cleanup incomplete: " + errors.join("; "));
  try { unlinkSync(config.stateFile); }
  catch (error) {
    if (error?.code !== "ENOENT") {
      throw new Error("Staging resources were cleaned but the recovery state file could not be removed");
    }
  }
}


export async function cleanupStagingResources(config) {
  return cleanup(config);
}

async function deleteIfPresent(config, method, path, label) {
  try {
    await cloudflareApi(config, method, path);
    console.log("Cleaned up staging resource: " + label);
  } catch (error) {
    if (!String(error?.message || "").includes("HTTP 404")) throw error;
    console.log("Staging resource already absent: " + label);
  }
}

async function main() {
  const command = process.argv[2];
  const config = envConfig(process.env, command !== "qualify");
  if (command === "preflight") {
    const result = await preflight(config);
    console.log("Cloudflare permission and collision preflight passed (" + result.permissions.join(", ") + ")");
  } else if (command === "create") {
    await createResources(config);
    console.log("Ephemeral Cloudflare Tunnel, mTLS certificates, and VPC Service created");
  } else if (command === "worker-id") {
    await getWorker(config);
  } else if (command === "worker-url") {
    await getWorkerUrl(config);
  } else if (command === "wait-tunnel") {
    await waitForTunnel(config);
    console.log("Cloudflare Tunnel is healthy");
  } else if (command === "qualify") {
    await qualify(config);
  } else if (command === "cleanup") {
    await cleanup(config);
  } else {
    throw new Error("Usage: cloudflare-staging.mjs <preflight|create|worker-id|worker-url|wait-tunnel|qualify|cleanup>");
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(resolve(process.argv[1])).href) {
  main().catch((error) => {
    console.error(error instanceof Error ? error.message : "Cloudflare staging operation failed");
    process.exitCode = 1;
  });
}
