import test from "node:test";
import assert from "node:assert/strict";
import {
  browserGuardrailsForUrl,
  installBrowserRequestPolicy,
  isSafePublicBrowserUrl,
} from "../src/browser_url_policy.ts";

test("browser URL policy accepts only public HTTPS DNS names", () => {
  assert.equal(isSafePublicBrowserUrl("https://www.example.com/research"), true);
  assert.equal(isSafePublicBrowserUrl("https://subdomain.example.co.uk/path"), true);

  const rejected = [
    "http://example.com/",
    "file:///etc/passwd",
    "javascript:alert(1)",
    "https://localhost/",
    "https://service.localhost/",
    "https://router.local/",
    "https://metadata.internal/",
    "https://host.test/",
    "https://host.invalid/",
    "https://host.example/",
    "https://nas.lan/",
    "https://router.home.arpa/",
    "https://printer.home/",
    "https://intranet.corp/",
    "https://service.private/",
    "https://service.onion/",
    "https://127.0.0.1/",
    "https://10.0.0.1/",
    "https://192.168.1.1/",
    "https://169.254.169.254/",
    "https://172.16.0.1/",
    "https://[::1]/",
    "https://[fd00::1]/",
    "https://user:password@example.com/",
    "https://example.com./",
    "https://example.com:8443/",
    "https://2130706433/",
    "not a URL",
  ];
  for (const url of rejected) {
    assert.equal(isSafePublicBrowserUrl(url), false, url);
  }
});

test("Browser Run guardrails allow only the target hostname and its www alias", () => {
  assert.deepEqual(browserGuardrailsForUrl("https://support.example.com/help"), {
    allowedDomains: ["support.example.com", "www.support.example.com"],
  });
  assert.deepEqual(browserGuardrailsForUrl("https://www.example.com/help"), {
    allowedDomains: ["www.example.com", "example.com"],
  });
  assert.throws(() => browserGuardrailsForUrl("http://example.com/"));
});

test("browser interception blocks unsafe redirect and subresource requests before navigation", async () => {
  let handler;
  let interceptionEnabled = false;
  let serviceWorkersBypassed = false;
  const page = {
    async setBypassServiceWorker(enabled) { serviceWorkersBypassed = enabled; },
    async setRequestInterception(enabled) { interceptionEnabled = enabled; },
    on(event, callback) {
      assert.equal(event, "request");
      handler = callback;
    },
  };
  await installBrowserRequestPolicy(page);
  assert.equal(interceptionEnabled, true);
  assert.equal(serviceWorkersBypassed, true);
  assert.equal(typeof handler, "function");

  async function check(url) {
    const outcome = { continued: false, aborted: false };
    handler({
      url: () => url,
      continue: async () => { outcome.continued = true; },
      abort: async () => { outcome.aborted = true; },
    });
    await new Promise((resolve) => setImmediate(resolve));
    return outcome;
  }

  assert.deepEqual(await check("https://www.example.com/next"), {
    continued: true,
    aborted: false,
  });
  assert.deepEqual(await check("https://127.0.0.1/admin"), {
    continued: false,
    aborted: true,
  });
  assert.deepEqual(await check("https://169.254.169.254/latest/meta-data"), {
    continued: false,
    aborted: true,
  });
  assert.deepEqual(await check("http://example.com/redirect"), {
    continued: false,
    aborted: true,
  });
});
