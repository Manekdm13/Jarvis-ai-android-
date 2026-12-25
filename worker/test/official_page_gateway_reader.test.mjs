import test from "node:test";
import assert from "node:assert/strict";
import { readQualifiedOfficialPage } from "../src/official_page_gateway_reader.ts";

const SOURCE_URL = "https://support.peopleperhour.com/hc/en-us/articles/payment-methods";
const TOKEN = "eyJhbGciOiJFUzI1NiJ9.eyJzdWIiOiJ3b3JrZXIifQ.signature";

function createResponse() {
  return new Response("Pakistan payout information", {
    status: 200,
    headers: {
      "content-type": "text/plain; charset=utf-8",
      "x-jarvis-final-url": SOURCE_URL,
      "x-jarvis-http-status": "200",
    },
  });
}

function bindings() {
  const calls = [];
  let tokenCalls = 0;
  return {
    calls,
    get tokenCalls() { return tokenCalls; },
    OFFICIAL_PAGE_EGRESS_OIDC: {
      async getToken() {
        tokenCalls++;
        return TOKEN;
      },
    },
    OFFICIAL_PAGE_EGRESS: {
      async fetch(input, init) {
        calls.push({ input: String(input), init });
        return createResponse();
      },
    },
  };
}

test("official-page reader is disabled by default and performs no token or VPC call", async () => {
  const resources = bindings();
  await assert.rejects(
    readQualifiedOfficialPage(resources, SOURCE_URL, new AbortController().signal),
    /remains disabled/i,
  );
  assert.equal(resources.tokenCalls, 0);
  assert.equal(resources.calls.length, 0);
});

test("official-page reader requires the exact lowercase qualification value", async (t) => {
  for (const value of ["TRUE", "True", "1", "yes", " false ", undefined]) {
    await t.test(String(value), async () => {
      const resources = bindings();
      resources.OFFICIAL_PAGE_READER_EGRESS_QUALIFIED = value;
      await assert.rejects(
        readQualifiedOfficialPage(resources, SOURCE_URL, new AbortController().signal),
        /remains disabled/i,
      );
      assert.equal(resources.tokenCalls, 0);
      assert.equal(resources.calls.length, 0);
    });
  }
});

test("qualified reader fails closed when either private binding is missing", async (t) => {
  await t.test("missing VPC binding", async () => {
    const resources = bindings();
    resources.OFFICIAL_PAGE_READER_EGRESS_QUALIFIED = "true";
    delete resources.OFFICIAL_PAGE_EGRESS;
    await assert.rejects(
      readQualifiedOfficialPage(resources, SOURCE_URL, new AbortController().signal),
      /not configured/i,
    );
    assert.equal(resources.tokenCalls, 0);
    assert.equal(resources.calls.length, 0);
  });
  await t.test("missing OIDC binding", async () => {
    const resources = bindings();
    resources.OFFICIAL_PAGE_READER_EGRESS_QUALIFIED = "true";
    delete resources.OFFICIAL_PAGE_EGRESS_OIDC;
    await assert.rejects(
      readQualifiedOfficialPage(resources, SOURCE_URL, new AbortController().signal),
      /not configured/i,
    );
    assert.equal(resources.tokenCalls, 0);
    assert.equal(resources.calls.length, 0);
  });
});

test("exactly qualified reader invokes only the pinned VPC client", async () => {
  const resources = bindings();
  resources.OFFICIAL_PAGE_READER_EGRESS_QUALIFIED = "true";
  const result = await readQualifiedOfficialPage(
    resources, SOURCE_URL, new AbortController().signal,
  );

  assert.deepEqual(result, {
    finalUrl: SOURCE_URL,
    httpStatus: 200,
    title: "",
    text: "Pakistan payout information",
  });
  assert.equal(resources.tokenCalls, 1);
  assert.equal(resources.calls.length, 1);
  assert.equal(resources.calls[0].input, "https://localhost/v1/read");
  assert.equal(resources.calls[0].init.redirect, "manual");
});

test("pinned VPC errors propagate and never trigger an alternate fetch", async () => {
  const resources = bindings();
  resources.OFFICIAL_PAGE_READER_EGRESS_QUALIFIED = "true";
  resources.OFFICIAL_PAGE_EGRESS.fetch = async () => {
    resources.calls.push({ input: "https://localhost/v1/read" });
    throw new Error("private VPC unavailable");
  };
  await assert.rejects(
    readQualifiedOfficialPage(resources, SOURCE_URL, new AbortController().signal),
    /private VPC unavailable/,
  );
  assert.equal(resources.tokenCalls, 1);
  assert.equal(resources.calls.length, 1);
});
