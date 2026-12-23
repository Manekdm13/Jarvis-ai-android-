import test from "node:test";
import assert from "node:assert/strict";
import { createHash, createHmac } from "node:crypto";
import { createOfficialPageEgressAuthHeaders, readOfficialPageViaEgress } from "../src/official_page_egress_client.ts";

const secret = "0123456789abcdef0123456789abcdef";
const env = {
  OFFICIAL_PAGE_EGRESS_URL: "https://egress.example.net/v1/read",
  OFFICIAL_PAGE_EGRESS_ALLOWED_HOST: "egress.example.net",
  OFFICIAL_PAGE_EGRESS_HMAC_SECRET: secret,
  OFFICIAL_PAGE_EGRESS_ACCESS_CLIENT_ID: "service-token-id",
  OFFICIAL_PAGE_EGRESS_ACCESS_CLIENT_SECRET: "service-token-secret",
};

test("Worker HMAC headers match the egress service canonical signature", async () => {
  const body = JSON.stringify({ url: "https://docs.example.com/terms" });
  const now = 1_800_000_000_000;
  const headers = await createOfficialPageEgressAuthHeaders(body, secret, now);
  const hash = createHash("sha256").update(body).digest("hex");
  assert.equal(headers["x-jarvis-timestamp"], String(now));
  assert.match(headers["x-jarvis-nonce"], /^[a-f0-9]{32}$/);
  assert.equal(headers["x-jarvis-body-sha256"], hash);
  const canonical = [String(now), headers["x-jarvis-nonce"], hash].join("\n");
  const expected = createHmac("sha256", secret).update(canonical).digest("hex");
  assert.equal(headers["x-jarvis-signature"], expected);
});

test("Worker client sends signed requests through Access and returns bounded plain text", async () => {
  let captured;
  const fetcher = async (url, init) => {
    captured = { url, init };
    return new Response("Official terms content", {
      status: 200,
      headers: {
        "content-type": "text/plain; charset=utf-8",
        "x-jarvis-final-url": "https://docs.example.com/terms",
        "x-jarvis-http-status": "200",
      },
    });
  };
  const result = await readOfficialPageViaEgress(env, "https://docs.example.com/terms", new AbortController().signal, fetcher);
  assert.equal(captured.url, env.OFFICIAL_PAGE_EGRESS_URL);
  assert.equal(captured.init.redirect, "error");
  assert.equal(captured.init.headers["CF-Access-Client-Id"], "service-token-id");
  assert.equal(captured.init.headers["CF-Access-Client-Secret"], "service-token-secret");
  assert.equal(result.finalUrl, "https://docs.example.com/terms");
  assert.equal(result.title, "");
  assert.equal(result.text, "Official terms content");
});

test("Worker client sends Access credentials only to the separately pinned egress hostname", async () => {
  let fetchCalls = 0;
  const fetcher = async () => {
    fetchCalls++;
    return new Response("must not run", { status: 502 });
  };

  await assert.rejects(
    readOfficialPageViaEgress(
      { ...env, OFFICIAL_PAGE_EGRESS_URL: "https://attacker.example.org/v1/read" },
      "https://docs.example.com/",
      new AbortController().signal,
      fetcher,
    ),
    /configured HTTPS host/i,
  );
  await assert.rejects(
    readOfficialPageViaEgress(
      { ...env, OFFICIAL_PAGE_EGRESS_ALLOWED_HOST: "egress.example.net:8443" },
      "https://docs.example.com/",
      new AbortController().signal,
      fetcher,
    ),
    /allowed hostname/i,
  );
  await assert.rejects(
    readOfficialPageViaEgress(
      { ...env, OFFICIAL_PAGE_EGRESS_ALLOWED_HOST: "127.0.0.1" },
      "https://docs.example.com/",
      new AbortController().signal,
      fetcher,
    ),
    /configured HTTPS host|allowed hostname/i,
  );
  assert.equal(fetchCalls, 0, "no credential-bearing request may leave for an unapproved host");
});

test("Worker client rejects cross-host final URLs and non-success egress responses", async () => {
  const crossHost = async () => new Response("blocked", {
    status: 200,
    headers: {
      "content-type": "text/plain",
      "x-jarvis-final-url": "https://attacker.example.net/",
      "x-jarvis-http-status": "200",
    },
  });
  await assert.rejects(readOfficialPageViaEgress(env, "https://docs.example.com/", new AbortController().signal, crossHost), /unapproved final URL/i);
  const failure = async () => new Response("no", { status: 502 });
  await assert.rejects(readOfficialPageViaEgress(env, "https://docs.example.com/", new AbortController().signal, failure), /failed closed/i);
});

test("Worker client rejects missing secrets, invalid endpoints and oversized responses", async () => {
  await assert.rejects(readOfficialPageViaEgress({ ...env, OFFICIAL_PAGE_EGRESS_HMAC_SECRET: "" }, "https://docs.example.com/", new AbortController().signal), /not configured/i);
  await assert.rejects(readOfficialPageViaEgress({ ...env, OFFICIAL_PAGE_EGRESS_ALLOWED_HOST: "" }, "https://docs.example.com/", new AbortController().signal), /not configured/i);
  await assert.rejects(readOfficialPageViaEgress({ ...env, OFFICIAL_PAGE_EGRESS_URL: "http://egress.example.net/v1/read" }, "https://docs.example.com/", new AbortController().signal), /HTTPS/i);
  await assert.rejects(readOfficialPageViaEgress({ ...env, OFFICIAL_PAGE_EGRESS_URL: "https://1.1.1.1/v1/read" }, "https://docs.example.com/", new AbortController().signal), /HTTPS/i);
  const huge = async () => new Response(new ReadableStream({
    start(controller) { controller.enqueue(new Uint8Array(1024 * 1024)); controller.enqueue(new Uint8Array(1)); controller.close(); },
  }), {
    status: 200,
    headers: {
      "content-type": "text/plain",
      "x-jarvis-final-url": "https://docs.example.com/",
      "x-jarvis-http-status": "200",
    },
  });
  await assert.rejects(readOfficialPageViaEgress(env, "https://docs.example.com/", new AbortController().signal, huge), /byte limit/i);
});


test("Worker client sanitizes active and hidden elements before extracting text", async () => {
  const original = globalThis.HTMLRewriter;
  const selectors = [];
  globalThis.HTMLRewriter = class {
    handlers = new Map();
    on(selector, handler) {
      selectors.push(selector);
      this.handlers.set(selector, handler);
      return this;
    }
    transform(response) {
      const handlers = this.handlers;
      return new Response(new ReadableStream({
        async start(controller) {
          let html = await response.text();
          if (handlers.has("script,style,noscript,svg,template,iframe,object,embed")) {
            html = html.replace(
              /<(script|style|noscript|svg|template|iframe|object|embed)\b[^>]*>[\s\S]*?<\/\1\s*>/gi,
              "",
            );
          } else {
            const title = html.match(/<title>([\s\S]*?)<\/title>/i)?.[1] || "";
            const body = html.match(/<body>([\s\S]*?)<\/body>/i)?.[1] || "";
            handlers.get("title")?.text?.({ text: title });
            handlers.get("body")?.text?.({ text: body.replace(/<[^>]*>/g, " ") });
            html = "";
          }
          controller.enqueue(new TextEncoder().encode(html));
          controller.close();
        },
      }));
    }
  };
  try {
    const fetcher = async () => new Response(
      "<html><head><title>Terms</title><script>hidden title payload</script></head><body><p>Public policy text</p><script>must not leak</script><style>also hidden</style></body></html>",
      {
        status: 200,
        headers: {
          "content-type": "text/html; charset=utf-8",
          "x-jarvis-final-url": "https://docs.example.com/terms",
          "x-jarvis-http-status": "200",
        },
      },
    );
    const result = await readOfficialPageViaEgress(
      env,
      "https://docs.example.com/terms",
      new AbortController().signal,
      fetcher,
    );
    assert.equal(result.title, "Terms");
    assert.equal(result.text, "Public policy text");
    assert.equal(result.text.includes("must not leak"), false);
    assert.equal(result.text.includes("also hidden"), false);
    assert.deepEqual(selectors, [
      "script,style,noscript,svg,template,iframe,object,embed",
      "title",
      "body",
    ]);
  } finally {
    if (original === undefined) delete globalThis.HTMLRewriter;
    else globalThis.HTMLRewriter = original;
  }
});



test("Worker client rejects internal DNS suffixes for both source and egress endpoint", async () => {
  await assert.rejects(readOfficialPageViaEgress(env, "https://metadata.arpa/", new AbortController().signal), /public HTTPS source/i);
  await assert.rejects(readOfficialPageViaEgress({ ...env, OFFICIAL_PAGE_EGRESS_URL: "https://egress.internal/v1/read", OFFICIAL_PAGE_EGRESS_ALLOWED_HOST: "egress.internal" }, "https://docs.example.com/", new AbortController().signal), /configured HTTPS host/i);
  await assert.rejects(readOfficialPageViaEgress({ ...env, OFFICIAL_PAGE_EGRESS_URL: "https://egress.localdomain/v1/read", OFFICIAL_PAGE_EGRESS_ALLOWED_HOST: "egress.localdomain" }, "https://docs.example.com/", new AbortController().signal), /configured HTTPS host/i);
});
