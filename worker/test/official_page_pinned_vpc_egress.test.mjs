import test from "node:test";
import assert from "node:assert/strict";
import { readOfficialPageWithPinnedEgress } from "../src/official_page_worker_egress.ts";

const SOURCE_URL = "https://developers.cloudflare.com/workers-vpc/";
const FINAL_URL = "https://developers.cloudflare.com/workers-vpc/";
const OIDC_TOKEN = "eyJhbGciOiJFUzI1NiJ9.eyJzdWIiOiJ3b3JrZXIifQ.signature";

function createResponse({
  status = 200,
  body = "Pinned egress response",
  contentType = "text/plain; charset=utf-8",
  finalUrl = FINAL_URL,
  upstreamStatus = "200",
  contentEncoding = "identity",
  contentLength,
} = {}) {
  const headers = new Headers({
    "content-type": contentType,
    "x-jarvis-final-url": finalUrl,
    "x-jarvis-http-status": upstreamStatus,
    "cache-control": "no-store",
  });
  if (contentEncoding) headers.set("content-encoding", contentEncoding);
  if (contentLength !== undefined) headers.set("content-length", String(contentLength));
  return new Response(body, { status, headers });
}

function createBindings(response = createResponse(), {
  token = OIDC_TOKEN,
  tokenError,
} = {}) {
  const calls = [];
  let tokenCalls = 0;
  const oidc = {
    async getToken() {
      tokenCalls++;
      if (tokenError) throw tokenError;
      return token;
    },
  };
  const egress = {
    async fetch(input, init) {
      calls.push({ input: String(input), init });
      return response;
    },
  };
  return { oidc, egress, calls, get tokenCalls() { return tokenCalls; } };
}

test("uses only the fixed VPC origin with a short-lived OIDC bearer and a fresh 128-bit nonce", async () => {
  const bindings = createBindings(createResponse({ body: "  pinned response\n" }));
  const result = await readOfficialPageWithPinnedEgress(SOURCE_URL, new AbortController().signal, bindings);

  assert.deepEqual(result, {
    finalUrl: FINAL_URL,
    httpStatus: 200,
    title: "",
    text: "pinned response",
  });
  assert.equal(bindings.tokenCalls, 1);
  assert.equal(bindings.calls.length, 1);
  const call = bindings.calls[0];
  assert.equal(call.input, "https://localhost/v1/read");
  assert.equal(call.init.method, "POST");
  assert.equal(call.init.redirect, "manual");
  assert.equal(call.init.headers.authorization, "Bearer " + OIDC_TOKEN);
  assert.equal(call.init.headers["content-type"], "application/json");
  assert.match(call.init.headers["x-jarvis-request-nonce"], /^[a-f0-9]{32}$/);
  assert.deepEqual(JSON.parse(call.init.body), { url: SOURCE_URL });
  assert.ok(call.init.signal instanceof AbortSignal);
});

test("mints a fresh OIDC token and request nonce for every read", async () => {
  const tokens = [
    "eyJhbGciOiJFUzI1NiJ9.eyJzdWIiOiJ3b3JrZXIxIn0.signature",
    "eyJhbGciOiJFUzI1NiJ9.eyJzdWIiOiJ3b3JrZXIyIn0.signature",
  ];
  let tokenIndex = 0;
  const calls = [];
  const bindings = {
    oidc: {
      async getToken() {
        const token = tokens[tokenIndex++];
        return token;
      },
    },
    egress: {
      async fetch(input, init) {
        calls.push({ input: String(input), init });
        return createResponse();
      },
    },
  };

  await readOfficialPageWithPinnedEgress(SOURCE_URL, new AbortController().signal, bindings);
  await readOfficialPageWithPinnedEgress(SOURCE_URL, new AbortController().signal, bindings);

  assert.equal(tokenIndex, 2);
  assert.equal(calls.length, 2);
  assert.notEqual(calls[0].init.headers.authorization, calls[1].init.headers.authorization);
  assert.notEqual(
    calls[0].init.headers["x-jarvis-request-nonce"],
    calls[1].init.headers["x-jarvis-request-nonce"],
  );
});

test("sanitizes HTML from the pinned service before extracting title and body text", async () => {
  const html = [
    "<html><head><title>Trusted page title</title>",
    "<script>SECRET_TITLE</script></head><body>",
    "<h1>Visible heading</h1><p>Visible paragraph</p>",
    "<script>SECRET_SCRIPT</script><style>SECRET_STYLE</style>",
    "<iframe>SECRET_FRAME</iframe><object>SECRET_OBJECT</object>",
    "</body></html>",
  ].join("");
  const bindings = createBindings(createResponse({
    body: html,
    contentType: "text/html; charset=utf-8",
  }));

  const result = await readOfficialPageWithPinnedEgress(SOURCE_URL, new AbortController().signal, bindings);

  assert.equal(result.title, "Trusted page title");
  assert.equal(result.text, "Visible heading Visible paragraph");
  assert.doesNotMatch(result.title + " " + result.text, /SECRET_/);
});

test("rejects non-public, non-HTTPS, credentialed, and non-default-port source URLs before requesting OIDC", async (t) => {
  const invalid = [
    "http://developers.cloudflare.com/",
    "https://127.0.0.1/",
    "https://localhost/",
    "https://user:password@developers.cloudflare.com/",
    "https://developers.cloudflare.com:8443/",
    "https://developers.cloudflare.com./",
  ];
  for (const url of invalid) {
    await t.test(url, async () => {
      const bindings = createBindings();
      await assert.rejects(
        readOfficialPageWithPinnedEgress(url, new AbortController().signal, bindings),
      );
      assert.equal(bindings.tokenCalls, 0);
      assert.equal(bindings.calls.length, 0);
    });
  }
});

test("fails closed when OIDC token acquisition fails", async () => {
  const bindings = createBindings(createResponse(), {
    tokenError: new Error("OIDC binding unavailable"),
  });
  await assert.rejects(
    readOfficialPageWithPinnedEgress(SOURCE_URL, new AbortController().signal, bindings),
    /OIDC binding unavailable/,
  );
  assert.equal(bindings.calls.length, 0);
});

test("requires both VPC and OIDC bindings before any request is sent", async (t) => {
  await t.test("missing VPC binding", async () => {
    let tokenCalls = 0;
    await assert.rejects(
      readOfficialPageWithPinnedEgress(SOURCE_URL, new AbortController().signal, {
        oidc: { async getToken() { tokenCalls++; return OIDC_TOKEN; } },
      }),
      /VPC and OIDC bindings/i,
    );
    assert.equal(tokenCalls, 0);
  });
  await t.test("missing OIDC binding", async () => {
    let vpcCalls = 0;
    await assert.rejects(
      readOfficialPageWithPinnedEgress(SOURCE_URL, new AbortController().signal, {
        egress: { async fetch() { vpcCalls++; return createResponse(); } },
      }),
      /VPC and OIDC bindings/i,
    );
    assert.equal(vpcCalls, 0);
  });
});

test("bounds OIDC token acquisition and VPC response waits with one total deadline", async (t) => {
  await t.test("OIDC token acquisition", async () => {
    let vpcCalls = 0;
    await assert.rejects(
      readOfficialPageWithPinnedEgress(SOURCE_URL, new AbortController().signal, {
        oidc: { getToken: () => new Promise(() => {}) },
        egress: { async fetch() { vpcCalls++; return createResponse(); } },
      }, 5),
      /timed out/i,
    );
    assert.equal(vpcCalls, 0);
  });
  await t.test("VPC response", async () => {
    let requestSignal;
    await assert.rejects(
      readOfficialPageWithPinnedEgress(SOURCE_URL, new AbortController().signal, {
        oidc: { async getToken() { return OIDC_TOKEN; } },
        egress: {
          fetch(_input, init) {
            requestSignal = init.signal;
            return new Promise(() => {});
          },
        },
      }, 5),
      /timed out/i,
    );
    assert.ok(requestSignal instanceof AbortSignal);
    assert.equal(requestSignal.aborted, true);
  });
});

test("rejects final URLs that leave the original hostname or use an unapproved transport", async (t) => {
  for (const finalUrl of [
    "https://attacker.example/redirected",
    "http://developers.cloudflare.com/",
    "https://developers.cloudflare.com:8443/",
    "https://user:pass@developers.cloudflare.com/",
  ]) {
    await t.test(finalUrl, async () => {
      const bindings = createBindings(createResponse({ finalUrl }));
      await assert.rejects(
        readOfficialPageWithPinnedEgress(SOURCE_URL, new AbortController().signal, bindings),
        /final URL/i,
      );
    });
  }
});

test("rejects malformed OIDC tokens before private egress", async () => {
  const bindings = createBindings(createResponse(), { token: "not-a-jwt" });
  await assert.rejects(
    readOfficialPageWithPinnedEgress(SOURCE_URL, new AbortController().signal, bindings),
    /invalid token/i,
  );
  assert.equal(bindings.calls.length, 0);
});

test("rejects private-service failures instead of falling back to global Fetch", async () => {
  const bindings = createBindings(createResponse({ status: 502 }));
  await assert.rejects(
    readOfficialPageWithPinnedEgress(SOURCE_URL, new AbortController().signal, bindings),
    /private egress|VPC|upstream/i,
  );
  assert.equal(bindings.calls.length, 1);
});

test("rejects a private-service response that reports a different final hostname", async () => {
  const bindings = createBindings(createResponse({
    finalUrl: "https://attacker.example/redirected",
  }));
  await assert.rejects(
    readOfficialPageWithPinnedEgress(SOURCE_URL, new AbortController().signal, bindings),
    /final URL|hostname|same host/i,
  );
});

test("rejects a private-service response whose upstream status is not 200", async () => {
  const bindings = createBindings(createResponse({ upstreamStatus: "302" }));
  await assert.rejects(
    readOfficialPageWithPinnedEgress(SOURCE_URL, new AbortController().signal, bindings),
    /upstream status/i,
  );
});

test("rejects unsupported media types and compressed responses", async (t) => {
  for (const [name, response] of [
    ["image response", createResponse({ contentType: "image/png" })],
    ["compressed response", createResponse({ contentEncoding: "gzip" })],
  ]) {
    await t.test(name, async () => {
      const bindings = createBindings(response);
      await assert.rejects(
        readOfficialPageWithPinnedEgress(SOURCE_URL, new AbortController().signal, bindings),
      );
    });
  }
});

test("rejects oversized responses from the private service before buffering them", async () => {
  const bindings = createBindings(createResponse({
    body: "",
    contentLength: 1024 * 1024 + 1,
  }));
  await assert.rejects(
    readOfficialPageWithPinnedEgress(SOURCE_URL, new AbortController().signal, bindings),
    /byte limit|size limit/i,
  );
});

test("propagates caller cancellation to the VPC request and fails closed", async () => {
  const controller = new AbortController();
  let requestSignal;
  const bindings = createBindings();
  bindings.egress.fetch = async (_input, init) => {
    requestSignal = init.signal;
    controller.abort(new Error("caller cancelled"));
    await new Promise((resolve) => setTimeout(resolve, 0));
    throw requestSignal.reason;
  };
  await assert.rejects(
    readOfficialPageWithPinnedEgress(SOURCE_URL, controller.signal, bindings),
    /cancel|abort/i,
  );
  assert.ok(requestSignal instanceof AbortSignal);
  assert.equal(requestSignal.aborted, true);
});
