import test from "node:test";
import assert from "node:assert/strict";
import {
  browserGuardrailsForUrl,
  installBrowserRequestPolicy,
  isPublicIpAddress,
  isSafePublicBrowserUrl,
  resolvesOnlyToPublicAddresses,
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
    "https://localhost.localdomain/",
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
    "https://127.0.0.1.nip.io/",
    "https://10.0.0.1.sslip.io/",
    "https://127.0.0.1.localtest.me/",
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

test("DNS address policy rejects private, special-purpose and non-global addresses", () => {
  for (const address of [
    "0.0.0.0", "10.0.0.1", "100.64.0.1", "127.0.0.1", "169.254.169.254",
    "172.16.0.1", "192.0.2.1", "192.88.99.1", "192.168.1.1", "198.18.0.1", "224.0.0.1",
    "::", "::1", "::ffff:127.0.0.1", "fc00::1", "fd12:3456::1",
    "fe80::1", "ff02::1", "2001:db8::1", "3fff::1", "2002:7f00:1::1", "64:ff9b::7f00:1",
  ]) {
    assert.equal(isPublicIpAddress(address), false, address);
  }
  for (const address of ["8.8.8.8", "1.1.1.1", "2606:4700:4700::1111", "2001:4860:4860::8888"]) {
    assert.equal(isPublicIpAddress(address), true, address);
  }
});

test("DNS policy fails closed on private or missing answers", async () => {
  const originalFetch = globalThis.fetch;
  try {
    globalThis.fetch = async (input) => {
      const url = new URL(String(input));
      const type = url.searchParams.get("type");
      const answer = type === "A"
        ? [{ type: 1, data: "203.0.113.9" }]
        : [];
      return new Response(JSON.stringify({ Status: 0, Answer: answer }), {
        status: 200,
        headers: { "content-type": "application/dns-json" },
      });
    };
    assert.equal(await resolvesOnlyToPublicAddresses("example.com"), false);
    globalThis.fetch = async (input) => {
      const url = new URL(String(input));
      const type = url.searchParams.get("type");
      const answer = type === "A"
        ? [{ type: 1, data: "93.184.216.34" }]
        : [{ type: 28, data: "fe80::1" }];
      return new Response(JSON.stringify({ Status: 0, Answer: answer }), {
        status: 200,
        headers: { "content-type": "application/dns-json" },
      });
    };
    assert.equal(await resolvesOnlyToPublicAddresses("example.com"), false);
    globalThis.fetch = async (input) => {
      const url = new URL(String(input));
      const type = url.searchParams.get("type");
      const answer = type === "A"
        ? [{ type: 1, data: "93.184.216.34" }]
        : [{ type: 28, data: "2606:2800:220:1:248:1893:25c8:1946" }];
      return new Response(JSON.stringify({ Status: 0, Answer: answer }), {
        status: 200,
        headers: { "content-type": "application/dns-json" },
      });
    };
    assert.equal(await resolvesOnlyToPublicAddresses("example.com"), true);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("DNS policy rejects private address hints in HTTPS records", async () => {
  const originalFetch = globalThis.fetch;
  try {
    globalThis.fetch = async (input) => {
      const type = new URL(String(input)).searchParams.get("type");
      const answer = type === "A"
        ? [{ type: 1, data: "93.184.216.34" }]
        : type === "AAAA"
          ? [{ type: 28, data: "2606:2800:220:1:248:1893:25c8:1946" }]
          : [{ type: 65, data: '1 . alpn="h3" ipv4hint=127.0.0.1' }];
      return new Response(JSON.stringify({ Status: 0, Answer: answer }), {
        status: 200,
        headers: { "content-type": "application/dns-json" },
      });
    };
    assert.equal(await resolvesOnlyToPublicAddresses("example.com"), false);

    globalThis.fetch = async (input) => {
      const type = new URL(String(input)).searchParams.get("type");
      const answer = type === "A"
        ? [{ type: 1, data: "93.184.216.34" }]
        : type === "AAAA"
          ? [{ type: 28, data: "2606:2800:220:1:248:1893:25c8:1946" }]
          : [{ type: 65, data: '1 . alpn="h3" ipv6hint=fe80::1' }];
      return new Response(JSON.stringify({ Status: 0, Answer: answer }), {
        status: 200,
        headers: { "content-type": "application/dns-json" },
      });
    };
    assert.equal(await resolvesOnlyToPublicAddresses("example.com"), false);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("DNS policy fails closed when the resolver is unavailable", async () => {
  const originalFetch = globalThis.fetch;
  try {
    globalThis.fetch = async () => { throw new Error("DNS resolver unavailable"); };
    assert.equal(await resolvesOnlyToPublicAddresses("example.com"), false);
  } finally {
    globalThis.fetch = originalFetch;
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
  const resolvedHosts = [];
  await installBrowserRequestPolicy(
    page,
    async hostname => {
      resolvedHosts.push(hostname);
      return hostname === "www.example.com";
    },
    ["www.example.com", "rebind.example.com"],
  );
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
  assert.deepEqual(await check("https://rebind.example.com/private"), {
    continued: false,
    aborted: true,
  });
  assert.deepEqual(await check("https://cdn.other.com/resource"), {
    continued: false,
    aborted: true,
  });
  assert.equal(resolvedHosts.includes("cdn.other.com"), false,
    "Hosts outside Browser Run's allowlist must be blocked before DNS lookup.");
});
