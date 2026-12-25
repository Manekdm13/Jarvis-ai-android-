import test from "node:test";
import assert from "node:assert/strict";
import { existsSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import {
  buildVPCServicePayload,
  hasAccountPermission,
  verifyVPCServiceConfiguration,
  validateStagingWorkerUrl,
  listAllPages,
  resolveAccountPermissionIds,
  selectRequiredPermissionIds,
  loadAccountPermissionGroupIds,
  inspectCloudflareApiToken,
  validateStagingAccountIsolation,
  validateAccountOwnedTokenPolicyScope,
  verifyStagingResourceIdentity,
  readBoundedJsonResponse,
  findRemainingStagingResources,
  verifyNoStagingResources,
  removeSensitiveStagingCredentialFiles,
  cleanupStagingResources,
} from "../official-page-egress-staging/scripts/cloudflare-staging.mjs";

const accountId = "a".repeat(32);
const expected = {
  name: "jarvis-egress-staging-vpc-123-1",
  tunnelId: "12345678-1234-4234-8234-123456789abc",
  originCaId: "22345678-1234-4234-8234-123456789abc",
  clientCertificateId: "32345678-1234-4234-8234-123456789abc",
};

test("Cloudflare preflight resolves each required account permission by exact name", async () => {
  const names = ["Cloudflare Tunnel Write", "Connectivity Directory Admin"];
  const ids = new Map(names.map((name, index) => [name, String(index + 1).repeat(32)]));
  const calls = [];
  const result = await loadAccountPermissionGroupIds({ accountId, token: "test-token" }, names, async (input, init) => {
    const url = new URL(input);
    calls.push({ url, init });
    const name = url.searchParams.get("name");
    const id = ids.get(name);
    return new Response(JSON.stringify({
      success: true,
      result: id ? [{ id, name, scopes: ["com.cloudflare.api.account"], is_selectable: true }] : [],
    }), { status: 200, headers: { "content-type": "application/json" } });
  });
  assert.deepEqual([...result.entries()], names.map((name, index) => [name, String(index + 1).repeat(32)]));
  assert.deepEqual(calls.map((call) => call.url.searchParams.get("name")), names);
  assert.ok(calls.every((call) => call.url.searchParams.get("scope") === "com.cloudflare.api.account"));
  assert.ok(calls.every((call) => call.init.redirect === "error"));
});

test("Cloudflare preflight inspects a user-owned API token using user token endpoints", async () => {
  const calls = [];
  const policy = { effect: "allow", resources: { ["com.cloudflare.api.account." + accountId]: "*" }, permission_groups: [] };
  const config = { accountId, token: "cfut_" + "u".repeat(48) };
  const result = await inspectCloudflareApiToken(config, async (input, init) => {
    const url = new URL(input);
    calls.push({ path: url.pathname, init });
    if (url.pathname === "/client/v4/user/tokens/verify") {
      return new Response(JSON.stringify({ success: true, result: { id: "a".repeat(32), status: "active" } }), {
        status: 200, headers: { "content-type": "application/json" },
      });
    }
    if (url.pathname === "/client/v4/user/tokens/" + "a".repeat(32)) {
      return new Response(JSON.stringify({ success: true, result: { policies: [policy] } }), {
        status: 200, headers: { "content-type": "application/json" },
      });
    }
    throw new Error("Unexpected endpoint " + url.pathname);
  });
  assert.equal(result.tokenType, "user");
  assert.equal(result.tokenId, "a".repeat(32));
  assert.deepEqual(result.policies, [policy]);
  assert.deepEqual(calls.map((call) => call.path), [
    "/client/v4/user/tokens/verify",
    "/client/v4/user/tokens/" + "a".repeat(32),
  ]);
});

test("Cloudflare preflight inspects an account-owned API token using account token endpoints", async () => {
  const calls = [];
  const policy = { effect: "allow", resources: { ["com.cloudflare.api.account." + accountId]: "*" }, permission_groups: [] };
  const config = { accountId, token: "cfat_" + "a".repeat(48) };
  const result = await inspectCloudflareApiToken(config, async (input, init) => {
    const url = new URL(input);
    calls.push({ path: url.pathname, init });
    if (url.pathname === "/client/v4/accounts/" + accountId + "/tokens/verify") {
      return new Response(JSON.stringify({ success: true, result: { id: "b".repeat(32), status: "active" } }), {
        status: 200, headers: { "content-type": "application/json" },
      });
    }
    if (url.pathname === "/client/v4/accounts/" + accountId + "/tokens/" + "b".repeat(32)) {
      return new Response(JSON.stringify({ success: true, result: { policies: [policy] } }), {
        status: 200, headers: { "content-type": "application/json" },
      });
    }
    throw new Error("Unexpected endpoint " + url.pathname);
  });
  assert.equal(result.tokenType, "account");
  assert.equal(result.tokenId, "b".repeat(32));
  assert.deepEqual(result.policies, [policy]);
  assert.deepEqual(calls.map((call) => call.path), [
    "/client/v4/accounts/" + accountId + "/tokens/verify",
    "/client/v4/accounts/" + accountId + "/tokens/" + "b".repeat(32),
  ]);
});

test("Cloudflare preflight reports the token-type-specific metadata-read permission", async () => {
  const config = { accountId, token: "cfat_" + "a".repeat(48) };
  await assert.rejects(
    inspectCloudflareApiToken(config, async (input) => {
      const url = new URL(input);
      if (url.pathname === "/client/v4/accounts/" + accountId + "/tokens/verify") {
        return new Response(JSON.stringify({ success: true, result: { id: "c".repeat(32), status: "active" } }), {
          status: 200, headers: { "content-type": "application/json" },
        });
      }
      return new Response(JSON.stringify({ success: false, errors: [{ code: 10000, message: "Forbidden" }], result: null }), {
        status: 403, headers: { "content-type": "application/json" },
      });
    }),
    /Account API Tokens Read or Account API Tokens Write/i,
  );
});

test("Cloudflare account-token permission group lookup uses the account-scoped endpoint", async () => {
  const names = ["Connectivity Directory Admin"];
  const expectedId = "d".repeat(32);
  const calls = [];
  const result = await loadAccountPermissionGroupIds({ accountId, token: "cfat_test" }, names, async (input, init) => {
    const url = new URL(input);
    calls.push({ url, init });
    return new Response(JSON.stringify({ success: true, result: [{
      id: expectedId, name: names[0], scopes: ["com.cloudflare.api.account"], is_selectable: true,
    }] }), { status: 200, headers: { "content-type": "application/json" } });
  }, "account");
  assert.equal(result.get(names[0]), expectedId);
  assert.equal(calls[0].url.pathname, "/client/v4/accounts/" + accountId + "/tokens/permission_groups");
  assert.equal(calls[0].url.searchParams.get("scope"), "com.cloudflare.api.account");
  assert.equal(calls[0].url.searchParams.get("name"), names[0]);
  assert.equal(calls[0].init.redirect, "error");
});

test("VPC Service payload binds localhost through the ephemeral Tunnel and requires verify_full mTLS", () => {
  const payload = buildVPCServicePayload({
    name: expected.name,
    tunnelId: expected.tunnelId,
    originCaId: expected.originCaId,
    clientCertificateId: expected.clientCertificateId,
  });
  assert.deepEqual(payload, {
    name: expected.name,
    type: "http",
    host: { hostname: "localhost", resolver_network: { tunnel_id: expected.tunnelId } },
    https_port: 8787,
    tls_settings: {
      cert_verification_mode: "verify_full",
      certificate_authority: expected.originCaId,
      client_certificate: expected.clientCertificateId,
    },
  });
  assert.equal(Object.hasOwn(payload, "http_port"), false);
});

test("VPC Service read-back accepts only the exact reviewed mTLS configuration", () => {
  const payload = buildVPCServicePayload({
    name: expected.name,
    tunnelId: expected.tunnelId,
    originCaId: expected.originCaId,
    clientCertificateId: expected.clientCertificateId,
  });
  const actual = { ...payload, service_id: "42345678-1234-4234-8234-123456789abc" };
  assert.equal(verifyVPCServiceConfiguration(actual, expected), true);
  for (const mutate of [
    (value) => { value.tls_settings.cert_verification_mode = "verify_ca"; },
    (value) => { value.tls_settings.cert_verification_mode = "disabled"; },
    (value) => { value.tls_settings.certificate_authority = "wrong"; },
    (value) => { value.tls_settings.client_certificate = "wrong"; },
    (value) => { value.host.hostname = "127.0.0.1"; },
    (value) => { value.host.resolver_network.tunnel_id = "wrong"; },
    (value) => { value.https_port = 443; },
    (value) => { value.http_port = 8080; },
  ]) {
    const changed = structuredClone(actual);
    mutate(changed);
    assert.equal(verifyVPCServiceConfiguration(changed, expected), false);
  }
});

test("VPC Service payload refuses missing resource identities", () => {
  assert.throws(() => buildVPCServicePayload({ name: expected.name, tunnelId: "", originCaId: expected.originCaId, clientCertificateId: expected.clientCertificateId }));
});

test("staging account isolation requires a distinct non-production Cloudflare account", () => {
  assert.equal(validateStagingAccountIsolation("a".repeat(32), "b".repeat(32)), true);
  assert.throws(() => validateStagingAccountIsolation("a".repeat(32), "a".repeat(32)), /production Cloudflare account/i);
  assert.throws(() => validateStagingAccountIsolation("a".repeat(32), ""), /both be configured/i);
  assert.throws(() => validateStagingAccountIsolation("invalid", "b".repeat(32)), /both be configured/i);
});

test("Cloudflare staging account token rejects user tokens, other accounts, wildcards and extra permissions", () => {
  const account = "a".repeat(32);
  const allowed = ["1".repeat(32), "2".repeat(32)];
  const valid = [{
    effect: "allow",
    resources: { ["com.cloudflare.api.account." + account]: "*" },
    permission_groups: [{ id: allowed[0] }, { id: allowed[1] }],
  }];
  assert.equal(validateAccountOwnedTokenPolicyScope(valid, account, allowed), true);
  assert.throws(() => validateAccountOwnedTokenPolicyScope([
    ...valid,
    { effect: "allow", resources: { ["com.cloudflare.api.account." + "b".repeat(32)]: "*" }, permission_groups: [{ id: allowed[0] }] },
  ], account, allowed), /unapproved account/i);
  assert.throws(() => validateAccountOwnedTokenPolicyScope([
    { effect: "allow", resources: { "com.cloudflare.api.account.*": "*" }, permission_groups: [{ id: allowed[0] }] },
  ], account, allowed), /unapproved account/i);
  assert.throws(() => validateAccountOwnedTokenPolicyScope([
    { effect: "allow", resources: { ["com.cloudflare.api.account." + account]: "*" }, permission_groups: [{ id: "f".repeat(32) }] },
  ], account, allowed), /unapproved account/i);
  assert.throws(() => validateAccountOwnedTokenPolicyScope([], account, allowed), /no explicit allow/i);
});

test("staging preflight selects one narrowest available permission per capability", () => {
  const narrowId = "1".repeat(32);
  const broadId = "2".repeat(32);
  const selected = selectRequiredPermissionIds([
    { label: "Worker deployment", alternatives: ["Workers Scripts Write", "Workers Admin"] },
  ], new Map([
    ["Workers Scripts Write", narrowId],
    ["Workers Admin", broadId],
  ]));
  assert.deepEqual(selected, [{ label: "Worker deployment", name: "Workers Scripts Write", id: narrowId }]);

  const account = "a".repeat(32);
  const exactPolicy = [{
    effect: "allow",
    resources: { ["com.cloudflare.api.account." + account]: "*" },
    permission_groups: [{ id: narrowId }],
  }];
  assert.equal(validateAccountOwnedTokenPolicyScope(exactPolicy, account, selected.map((item) => item.id)), true);
  assert.throws(() => validateAccountOwnedTokenPolicyScope([{
    effect: "allow",
    resources: { ["com.cloudflare.api.account." + account]: "*" },
    permission_groups: [{ id: narrowId }, { id: broadId }],
  }], account, selected.map((item) => item.id)), /unapproved account|permission scope/i);
  assert.throws(() => selectRequiredPermissionIds([
    { label: "Worker deployment", alternatives: ["Workers Scripts Write", "Workers Admin"] },
  ], new Map()), /missing a selectable account permission/i);
});

test("Cloudflare permission preflight requires immutable IDs and exact account scope with deny precedence", () => {
  const adminId = "1".repeat(32);
  const tunnelId = "2".repeat(32);
  const accountCatalogue = [
    { id: adminId, name: "Connectivity Directory Admin", scopes: ["com.cloudflare.api.account"], is_selectable: true },
    { id: tunnelId, name: "Cloudflare Tunnel Write", scopes: ["com.cloudflare.api.account"], is_selectable: true },
    { id: "3".repeat(32), name: "Connectivity Directory Admin", scopes: ["com.cloudflare.api.user"], is_selectable: true },
  ];
  const ids = resolveAccountPermissionIds(accountCatalogue, ["Connectivity Directory Admin", "Cloudflare Tunnel Write"]);
  assert.equal(ids.get("Connectivity Directory Admin"), adminId);
  assert.equal(ids.get("Cloudflare Tunnel Write"), tunnelId);
  assert.equal(resolveAccountPermissionIds([
    ...accountCatalogue,
    { id: "5".repeat(32), name: "Connectivity Directory Admin", scopes: ["com.cloudflare.api.account"], is_selectable: false },
  ], ["Connectivity Directory Admin"]).get("Connectivity Directory Admin"), adminId);
  assert.equal(resolveAccountPermissionIds(accountCatalogue, ["Missing Permission"]).has("Missing Permission"), false);
  assert.throws(() => resolveAccountPermissionIds([
    ...accountCatalogue,
    { id: "4".repeat(32), name: "Connectivity Directory Admin", scopes: ["com.cloudflare.api.account"] },
  ], ["Connectivity Directory Admin"]));

  const policy = {
    effect: "allow",
    resources: { ["com.cloudflare.api.account." + accountId]: "*" },
    permission_groups: [{ id: adminId, name: "Cosmetic / changeable display name" }],
  };
  assert.equal(hasAccountPermission([policy], [adminId], accountId), true);
  assert.equal(hasAccountPermission([policy], [adminId], "b".repeat(32)), false);
  assert.equal(hasAccountPermission([{ ...policy, effect: "deny" }], [adminId], accountId), false);
  assert.equal(hasAccountPermission([
    policy,
    { ...policy, effect: "deny" },
  ], [adminId], accountId), false);
  assert.equal(hasAccountPermission([
    { ...policy, resources: { ["com.cloudflare.api.account." + accountId]: false } },
  ], [adminId], accountId), false);
  assert.equal(hasAccountPermission([
    { ...policy, resources: { "com.cloudflare.api.account.*": "*" } },
  ], [adminId], accountId), false);
  assert.equal(hasAccountPermission([
    policy,
    { ...policy, effect: "deny", resources: { "com.cloudflare.api.account.*": "*" } },
  ], [adminId], accountId), false);
  assert.equal(hasAccountPermission([
    { ...policy, permission_groups: [{ name: "Connectivity Directory Admin" }] },
  ], [adminId], accountId), false);
});

test("Cloudflare cleanup verifies exact resource ID, name and critical configuration before deletion", () => {
  const worker = { id: "1".repeat(32), name: "jarvis-official-page-egress-staging-123-1" };
  assert.equal(verifyStagingResourceIdentity(worker, {
    id: worker.id, name: worker.name,
  }), true);
  assert.throws(() => verifyStagingResourceIdentity({ ...worker, name: "unrelated-worker" }, {
    id: worker.id, name: worker.name,
  }), /identity does not match/i);
  assert.throws(() => verifyStagingResourceIdentity({ ...worker, id: "2".repeat(32) }, {
    id: worker.id, name: worker.name,
  }), /identity does not match/i);
  const service = {
    service_id: "550e8400-e29b-41d4-a716-446655440000",
    name: "jarvis-egress-staging-vpc-123-1",
    type: "http",
    host: { hostname: "localhost", resolver_network: { tunnel_id: "12345678-1234-4234-8234-123456789abc" } },
    https_port: 8787,
    tls_settings: {
      cert_verification_mode: "verify_full",
      certificate_authority: "22345678-1234-4234-8234-123456789abc",
      client_certificate: "32345678-1234-4234-8234-123456789abc",
    },
  };
  const expectedService = {
    id: service.service_id,
    idField: "service_id",
    name: service.name,
    additionalCheck: (item) => item.type === "http" &&
      item.host?.resolver_network?.tunnel_id === service.host.resolver_network.tunnel_id &&
      item.https_port === 8787 &&
      item.tls_settings?.cert_verification_mode === "verify_full" &&
      item.tls_settings?.certificate_authority === service.tls_settings.certificate_authority &&
      item.tls_settings?.client_certificate === service.tls_settings.client_certificate,
  };
  assert.equal(verifyStagingResourceIdentity(service, expectedService), true);
  assert.throws(() => verifyStagingResourceIdentity({
    ...service, tls_settings: { ...service.tls_settings, cert_verification_mode: "disabled" },
  }, expectedService), /identity does not match/i);
});

test("staging qualification accepts bounded JSON only and rejects invalid media types and oversized bodies", async () => {
  const valid = new Response('{"passed":true}', {
    headers: { "content-type": "application/json; charset=utf-8" },
  });
  assert.deepEqual(await readBoundedJsonResponse(valid), { passed: true });
  await assert.rejects(
    readBoundedJsonResponse(new Response("<html>blocked</html>", {
      headers: { "content-type": "text/html" },
    })),
    /unexpected content type/i,
  );
  await assert.rejects(
    readBoundedJsonResponse(new Response('{"payload":"123456789"}', {
      headers: { "content-type": "application/json" },
    }), 8),
    /size limit/i,
  );
  await assert.rejects(
    readBoundedJsonResponse(new Response("{invalid}", {
      headers: { "content-type": "application/json" },
    })),
    /invalid JSON/i,
  );
});

test("staging Worker URL requires workers.dev enabled and preview URLs disabled", () => {
  const worker = { subdomain: { enabled: true, previews_enabled: false, url: "https://jarvis-staging.example.workers.dev" } };
  assert.equal(validateStagingWorkerUrl(worker), "https://jarvis-staging.example.workers.dev");
  assert.throws(() => validateStagingWorkerUrl({ subdomain: { enabled: false, url: worker.subdomain.url } }));
  assert.throws(() => validateStagingWorkerUrl({ subdomain: { enabled: true, previews_enabled: true, url: worker.subdomain.url } }));
  assert.throws(() => validateStagingWorkerUrl({ subdomain: { enabled: true, url: worker.subdomain.url } }));
  assert.throws(() => validateStagingWorkerUrl({ subdomain: { enabled: true, previews_enabled: false, url: "https://custom.example.com" } }));
  assert.throws(() => validateStagingWorkerUrl({ subdomain: { enabled: true, previews_enabled: false, url: "https://jarvis-staging.example.workers.dev/?token=bad" } }));
  assert.throws(() => validateStagingWorkerUrl({ subdomain: { enabled: true, previews_enabled: false, url: "https://user:pass@jarvis-staging.example.workers.dev/" } }));
});

test("Cloudflare resource inventory follows every page and refuses excess pagination", async () => {
  const calls = [];
  const fetchImpl = async (input, init) => {
    const url = new URL(input);
    calls.push({ url, init });
    const page = Number(url.searchParams.get("page"));
    const rows = page === 1 ? [{ id: "one" }, { id: "two" }] : [{ id: "three" }];
    return new Response(JSON.stringify({ success: true, result: rows }), {
      status: 200,
      headers: { "content-type": "application/json" },
    });
  };
  const result = await listAllPages({ accountId, token: "test-token" },
    "/accounts/" + accountId + "/cfd_tunnel?is_deleted=false",
    { perPage: 2, fetchImpl });
  assert.deepEqual(result.map((item) => item.id), ["one", "two", "three"]);
  assert.ok(calls.every((call) => call.url.pathname.startsWith("/client/v4/accounts/" + accountId + "/cfd_tunnel")));
  assert.deepEqual(calls.map((call) => call.url.searchParams.get("page")), ["1", "2"]);
  assert.ok(calls.every((call) => call.url.searchParams.get("per_page") === "2"));
  assert.ok(calls.every((call) => call.init.redirect === "error"));
  await assert.rejects(
    listAllPages({ accountId, token: "test-token" },
      "/accounts/" + accountId + "/cfd_tunnel",
      { perPage: 1, maxPages: 2, fetchImpl: async () => new Response(JSON.stringify({
        success: true, result: [{ id: "full-page" }],
      }), { status: 200, headers: { "content-type": "application/json" } }) }),
    /pagination exceeded/i,
  );
});


test("sensitive staging files are removed independently of ID-only recovery state", () => {
  const removed = [];
  const failures = removeSensitiveStagingCredentialFiles({
    tunnelTokenFile: "/tmp/jarvis-tunnel-token",
    bearerFile: "/tmp/jarvis-staging-bearer",
    stateFile: "/tmp/jarvis-staging-state.json",
  }, (file) => removed.push(file));
  assert.deepEqual(removed, ["/tmp/jarvis-tunnel-token", "/tmp/jarvis-staging-bearer"]);
  assert.deepEqual(failures, []);
  assert.equal(removed.includes("/tmp/jarvis-staging-state.json"), false);
});

test("sensitive-file cleanup refuses to unlink the ID-only recovery state path", () => {
  const attempted = [];
  const sharedPath = "/tmp/jarvis-staging-state.json";
  const failures = removeSensitiveStagingCredentialFiles({
    tunnelTokenFile: sharedPath,
    bearerFile: "/tmp/jarvis-staging-bearer",
    stateFile: sharedPath,
  }, (file) => attempted.push(file));
  assert.deepEqual(attempted, ["/tmp/jarvis-staging-bearer"]);
  assert.deepEqual(failures, [
    "staging Tunnel token path aliases the ID-only recovery state file",
  ]);
});

test("sensitive staging file deletion failures are reported without hiding them", () => {
  const failures = removeSensitiveStagingCredentialFiles({
    tunnelTokenFile: "/tmp/jarvis-tunnel-token",
    bearerFile: "/tmp/jarvis-staging-bearer",
  }, (file) => {
    if (file.endsWith("token")) {
      const error = new Error("permission denied");
      error.code = "EACCES";
      throw error;
    }
    const missing = new Error("already gone");
    missing.code = "ENOENT";
    throw missing;
  });
  assert.deepEqual(failures, ["could not remove sensitive Tunnel token file"]);
});

test("cleanup removes bearer and tunnel token files but preserves ID state when Cloudflare deletion fails", async () => {
  const directory = mkdtempSync(join(tmpdir(), "jarvis-egress-cleanup-"));
  const stateFile = join(directory, "state.json");
  const tunnelTokenFile = join(directory, "tunnel.token");
  const bearerFile = join(directory, "bearer.token");
  const config = {
    accountId,
    token: "test-token",
    workerName: "jarvis-official-page-egress-staging-123-1",
    serviceName: "jarvis-egress-staging-vpc-123-1",
    tunnelName: "jarvis-egress-staging-tunnel-123-1",
    originCaName: "jarvis-egress-staging-origin-ca-123-1",
    clientCertName: "jarvis-egress-staging-client-cert-123-1",
    stateFile,
    tunnelTokenFile,
    bearerFile,
  };
  writeFileSync(stateFile, JSON.stringify({ workerId: "worker-123" }), { mode: 0o600 });
  writeFileSync(tunnelTokenFile, "sensitive tunnel token", { mode: 0o600 });
  writeFileSync(bearerFile, "sensitive bearer", { mode: 0o600 });
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async (input, init = {}) => {
    const url = new URL(input);
    const method = init.method || "GET";
    if (url.pathname.endsWith("/workers/workers/worker-123") && method === "GET") {
      return new Response(JSON.stringify({
        success: true,
        result: { id: "worker-123", name: config.workerName },
      }), { status: 200, headers: { "content-type": "application/json" } });
    }
    if (url.pathname.endsWith("/workers/workers/worker-123") && method === "DELETE") {
      return new Response(JSON.stringify({
        success: false,
        errors: [{ code: 10000 }],
        result: null,
      }), { status: 403, headers: { "content-type": "application/json" } });
    }
    const result = url.pathname.endsWith("/workers/workers")
      ? [{ id: "worker-123", name: config.workerName }]
      : [];
    return new Response(JSON.stringify({ success: true, result }), {
      status: 200,
      headers: { "content-type": "application/json" },
    });
  };
  try {
    await assert.rejects(cleanupStagingResources(config), /cleanup incomplete/i);
  } finally {
    globalThis.fetch = originalFetch;
    assert.equal(existsSync(tunnelTokenFile), false);
    assert.equal(existsSync(bearerFile), false);
    assert.equal(existsSync(stateFile), true);
    rmSync(directory, { recursive: true, force: true });
  }
});

test("cleanup inventory identifies any surviving run-scoped Worker, VPC Service, Tunnel, or certificate", () => {
  const config = {
    workerName: "jarvis-official-page-egress-staging-123-1",
    serviceName: "jarvis-egress-staging-vpc-123-1",
    tunnelName: "jarvis-egress-staging-tunnel-123-1",
    originCaName: "jarvis-egress-staging-origin-ca-123-1",
    clientCertName: "jarvis-egress-staging-client-cert-123-1",
  };
  const resources = {
    workers: [{ name: config.workerName }],
    services: [{ name: config.serviceName }],
    tunnels: [{ name: "unrelated-tunnel" }],
    certificates: [{ name: config.clientCertName }],
  };
  assert.deepEqual(
    findRemainingStagingResources(resources, config),
    ["Worker", "VPC Service", "mTLS client certificate"],
  );
  assert.deepEqual(
    findRemainingStagingResources({ workers: [], services: [], tunnels: [], certificates: [] }, config),
    [],
  );
});

test("cleanup verification re-lists all resource types and retries eventual consistency", async () => {
  const config = {
    accountId,
    token: "test-token",
    workerName: "jarvis-official-page-egress-staging-123-1",
    serviceName: "jarvis-egress-staging-vpc-123-1",
    tunnelName: "jarvis-egress-staging-tunnel-123-1",
    originCaName: "jarvis-egress-staging-origin-ca-123-1",
    clientCertName: "jarvis-egress-staging-client-cert-123-1",
  };
  const paths = [];
  let inventoryCalls = 0;
  const fetchImpl = async (input, init) => {
    const url = new URL(input);
    paths.push(url.pathname);
    const currentInventory = inventoryCalls === 0;
    if (url.searchParams.get("page") === "1" && url.pathname.includes("/workers/workers")) {
      inventoryCalls++;
      return new Response(JSON.stringify({
        success: true,
        result: currentInventory ? [{ name: config.workerName }] : [],
      }), { status: 200, headers: { "content-type": "application/json" } });
    }
    return new Response(JSON.stringify({ success: true, result: [] }), {
      status: 200, headers: { "content-type": "application/json" },
    });
  };
  await verifyNoStagingResources(config, fetchImpl, { maxAttempts: 2, retryDelayMs: 0 });
  assert.equal(inventoryCalls, 2);
  assert.equal(paths.filter(path => path.includes("/workers/workers")).length, 2);
  assert.ok(paths.some(path => path.includes("/connectivity/directory/services")));
  assert.ok(paths.some(path => path.includes("/cfd_tunnel")));
  assert.ok(paths.some(path => path.includes("/mtls_certificates")));
});

test("cleanup verification fails when a run-scoped resource remains after the retry budget", async () => {
  const config = {
    accountId,
    token: "test-token",
    workerName: "jarvis-official-page-egress-staging-123-1",
    serviceName: "jarvis-egress-staging-vpc-123-1",
    tunnelName: "jarvis-egress-staging-tunnel-123-1",
    originCaName: "jarvis-egress-staging-origin-ca-123-1",
    clientCertName: "jarvis-egress-staging-client-cert-123-1",
  };
  const fetchImpl = async (input) => {
    const url = new URL(input);
    const result = url.pathname.includes("/workers/workers")
      ? [{ name: config.workerName }]
      : [];
    return new Response(JSON.stringify({ success: true, result }), {
      status: 200, headers: { "content-type": "application/json" },
    });
  };
  await assert.rejects(
    verifyNoStagingResources(config, fetchImpl, { maxAttempts: 1, retryDelayMs: 0 }),
    /staging cleanup verification found remaining resources.*Worker/i,
  );
});
