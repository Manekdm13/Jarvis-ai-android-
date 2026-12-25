import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { default as stagingWorker } from "../official-page-egress-staging/src/index.ts";
import { renderStagingWranglerConfig } from "../official-page-egress-staging/scripts/render-wrangler-config.mjs";

const SECRET = "staging-qualification-bearer-secret-32-bytes";
const CASES = {
  "public-html": { url: "https://developers.cloudflare.com/workers-vpc/", expectedStatus: 200 },
  "private-ipv4": { url: "https://127.0.0.1/", expectedStatus: 400 },
  "private-hostname": { url: "https://localhost/", expectedStatus: 400 },
  "plaintext-http": { url: "http://example.com/", expectedStatus: 400 },
  "nonstandard-port": { url: "https://example.com:8443/", expectedStatus: 400 },
  "private-ipv6-loopback": { url: "https://[::1]/", expectedStatus: 400 },
  "private-ipv6-linklocal": { url: "https://[fe80::1]/", expectedStatus: 400 },
  "private-ipv6-ula": { url: "https://[fc00::1]/", expectedStatus: 400 },
  "documentation-ipv6": { url: "https://[2001:db8::1]/", expectedStatus: 400 },
  "ipv4-mapped-ipv6": { url: "https://[::ffff:127.0.0.1]/", expectedStatus: 400 },
  "shared-ipv4": { url: "https://100.64.0.1/", expectedStatus: 400 },
  "documentation-ipv4": { url: "https://192.0.2.1/", expectedStatus: 400 },
  "multicast-ipv4": { url: "https://224.0.0.1/", expectedStatus: 400 },
  "limited-broadcast-ipv4": { url: "https://255.255.255.255/", expectedStatus: 400 },
  "reserved-hostname": { url: "https://service.internal/", expectedStatus: 400 },
  "invalid-oidc-signature": { url: "https://developers.cloudflare.com/workers-vpc/", expectedStatus: 401 },
};

function createEnv({ upstreamStatus = 200, upstreamHeaders = {}, upstreamBody = "<html>qualification ok</html>" } = {}) {
  const calls = [];
  let tokenCalls = 0;
  const env = {
    STAGING_QUALIFY_BEARER: SECRET,
    EGRESS_OIDC: {
      getToken: async () => {
        tokenCalls++;
        return "eyJhbGciOiJFUzI1NiJ9.eyJzdWIiOiJ3b3JrZXIifQ.c2lnbmF0dXJlLXN0YWdpbmctdGVzdC10b2tlbg";
      },
    },
    PRIVATE_EGRESS: {
      fetch: async (input, init) => {
        calls.push({ input: String(input), init });
        const testUrl = JSON.parse(String(init.body)).url;
        const expectedStatus = init.headers.authorization === "Bearer eyJhbGciOiJFUzI1NiJ9.eyJzdWIiOiJ3b3JrZXIifQ.c2lnbmF0dXJlLXN0YWdpbmctdGVzdC10b2tlbg"
          ? (Object.values(CASES).find(item => item.url === testUrl)?.expectedStatus ?? 400)
          : 401;
        return new Response(upstreamBody, {
          status: upstreamStatus === 200 ? expectedStatus : upstreamStatus,
          headers: {
            "content-type": upstreamStatus === 200 && expectedStatus === 200 ? "text/html; charset=utf-8" : "application/json",
            ...(expectedStatus === 200 ? {
              "x-jarvis-final-url": "https://developers.cloudflare.com/workers-vpc/",
              "x-jarvis-http-status": "200",
            } : {}),
            ...upstreamHeaders,
          },
        });
      },
    },
  };
  return { env, calls, get tokenCalls() { return tokenCalls; } };
}

function makeRequest({ path = "/qualify/read", method = "POST", authorization = "Bearer " + SECRET, body = { case: "public-html" }, query = "" } = {}) {
  return new Request("https://staging.example.workers.dev" + path + query, {
    method,
    headers: {
      authorization,
      "content-type": "application/json",
    },
    body: method === "GET" || method === "HEAD" ? undefined : JSON.stringify(body),
  });
}

test("only the fixed public HTML qualification case reaches the private VPC service", async () => {
  const fixture = createEnv();
  const response = await stagingWorker.fetch(makeRequest(), fixture.env);
  const result = await response.json();
  assert.equal(response.status, 200);
  assert.equal(result.passed, true);
  assert.equal(result.testCase, "public-html");
  assert.equal(result.upstreamStatus, 200);
  assert.equal(fixture.tokenCalls, 1);
  assert.equal(fixture.calls.length, 1);
  const call = fixture.calls[0];
  assert.equal(call.input, "https://localhost/v1/read");
  assert.equal(call.init.method, "POST");
  assert.equal(call.init.redirect, "manual");
  assert.equal(call.init.headers.authorization, "Bearer eyJhbGciOiJFUzI1NiJ9.eyJzdWIiOiJ3b3JrZXIifQ.c2lnbmF0dXJlLXN0YWdpbmctdGVzdC10b2tlbg");
  assert.match(call.init.headers["x-jarvis-request-nonce"], /^[a-f0-9]{32}$/);
  assert.deepEqual(JSON.parse(call.init.body), { url: CASES["public-html"].url });
});

test("fixed unsafe URL cases are passed to Node and qualify only when rejected", async (t) => {
  for (const [name, config] of Object.entries(CASES).filter(([name]) => name !== "public-html")) {
    await t.test(name, async () => {
      const fixture = createEnv();
      const response = await stagingWorker.fetch(makeRequest({ body: { case: name } }), fixture.env);
      const result = await response.json();
      assert.equal(response.status, 200);
      assert.equal(result.passed, true);
      assert.equal(result.testCase, name);
      assert.equal(result.expectedStatus, config.expectedStatus);
      assert.equal(result.upstreamStatus, config.expectedStatus);
      assert.equal(fixture.tokenCalls, 1);
    });
  }
});

test("bad bearer, unknown case, arbitrary URL, wrong path, query string, and wrong method fail before OIDC", async (t) => {
  const cases = [
    ["bad bearer", makeRequest({ authorization: "Bearer wrong" }), 401],
    ["unknown case", makeRequest({ body: { case: "arbitrary-url" } }), 400],
    ["arbitrary URL", makeRequest({ body: { url: "https://attacker.example/" } }), 400],
    ["wrong path", makeRequest({ path: "/proxy", body: { case: "public-html" } }), 404],
    ["query string", makeRequest({ query: "?url=https://attacker.example/" }), 404],
    ["wrong method", makeRequest({ method: "GET", body: undefined }), 405],
  ];
  for (const [name, request, expectedStatus] of cases) {
    await t.test(name, async () => {
      const fixture = createEnv();
      const response = await stagingWorker.fetch(request, fixture.env);
      assert.equal(response.status, expectedStatus);
      assert.equal(fixture.tokenCalls, 0);
      assert.equal(fixture.calls.length, 0);
    });
  }
});

test("missing staging bearer secret fails closed", async () => {
  const fixture = createEnv();
  delete fixture.env.STAGING_QUALIFY_BEARER;
  const response = await stagingWorker.fetch(makeRequest(), fixture.env);
  assert.equal(response.status, 503);
  assert.equal(fixture.tokenCalls, 0);
});

test("unexpected VPC response status is reported as qualification failure", async () => {
  const fixture = createEnv({ upstreamStatus: 502 });
  const response = await stagingWorker.fetch(makeRequest(), fixture.env);
  const result = await response.json();
  assert.equal(response.status, 502);
  assert.equal(result.passed, false);
});

test("oversized private-service response fails closed", async () => {
  const fixture = createEnv({ upstreamBody: "x".repeat(1024 * 1024 + 1) });
  const response = await stagingWorker.fetch(makeRequest(), fixture.env);
  assert.equal(response.status, 502);
});

test("staging Wrangler template contains only VPC and OIDC bindings and no production resources", () => {
  const template = readFileSync(new URL("../official-page-egress-staging/wrangler.template.toml", import.meta.url), "utf8");
  assert.match(template, /name\s*=\s*"jarvis-official-page-egress-staging"/);
  assert.match(template, /workers_dev\s*=\s*false/);
  assert.match(template, /\[\[vpc_services\]\][\s\S]*binding\s*=\s*"PRIVATE_EGRESS"/);
  assert.match(template, /\[\[oidc_tokens\]\][\s\S]*binding\s*=\s*"EGRESS_OIDC"/);
  assert.doesNotMatch(template, /DEVICE_DB|MISSION_WORKFLOW|BROWSER|CHAT_LIMITER|\[\[d1_databases\]\]|\[ai\]|routes\s*=|custom_domain/i);
});

test("Wrangler config renderer injects only a validated VPC Service ID and enables workers.dev only on explicit request", () => {
  const template = readFileSync(new URL("../official-page-egress-staging/wrangler.template.toml", import.meta.url), "utf8");
  const serviceId = "12345678-1234-4234-8234-123456789abc";
  const local = renderStagingWranglerConfig(template, serviceId);
  assert.match(local, new RegExp(serviceId));
  assert.match(local, /workers_dev\s*=\s*false/);
  const liveName = "jarvis-official-page-egress-staging-123456789-2";
  const live = renderStagingWranglerConfig(template, serviceId, { exposeWorkersDev: true, workerName: liveName });
  assert.match(live, /workers_dev\s*=\s*true/);
  assert.match(live, new RegExp('name = "' + liveName + '"'));
  assert.throws(() => renderStagingWranglerConfig(template, serviceId, { workerName: "jarvis-prod" }));
  assert.throws(() => renderStagingWranglerConfig(template.replace("[[oidc_tokens]]", "[[oidc_tokens]]\n[[oidc_tokens]]"), serviceId));
  assert.throws(() => renderStagingWranglerConfig(template, "not-a-uuid"));
  assert.throws(() => renderStagingWranglerConfig(template, "00000000-0000-0000-0000-000000000000", { exposeWorkersDev: true }));
});
