import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import {
  installOfficialPageRequestPolicy,
  isAllowedOfficialPageRequestUrl,
  areAllPublicEgressAddresses,
  isPublicEgressAddress,
  officialPageBrowserGuardrails,
  isOfficialPageReaderEgressQualified,
} from "../src/official_page_network_policy.ts";

test("official page request policy permits only HTTPS on the exact source hostname", () => {
  assert.equal(isAllowedOfficialPageRequestUrl("https://support.upwork.com/help", "support.upwork.com"), true);
  assert.equal(isAllowedOfficialPageRequestUrl("https://support.upwork.com:443/help", "support.upwork.com"), true);
  for (const url of [
    "http://support.upwork.com/help",
    "https://upwork.com/help",
    "https://cdn.support.upwork.com/app.js",
    "https://support.upwork.com.evil.example/help",
    "https://evil.example/",
    "https://user:pass@support.upwork.com/help",
    "https://support.upwork.com:8443/help",
    "javascript:alert(1)",
    "file:///etc/passwd",
    "not a URL",
  ]) {
    assert.equal(isAllowedOfficialPageRequestUrl(url, "support.upwork.com"), false, url);
  }
});

test("Browser Run session guardrails allow only the exact source hostname", () => {
  assert.deepEqual(officialPageBrowserGuardrails("Support.Upwork.com"), {
    allowedDomains: ["support.upwork.com"],
  });
});

test("request interception continues same-host HTTPS and aborts redirects and third-party resources", async () => {
  const listeners = [];
  const calls = [];
  const page = {
    async setRequestInterception(enabled) {
      calls.push(["interception", enabled]);
    },
    on(event, listener) {
      calls.push(["listener", event]);
      listeners.push(listener);
    },
  };
  await installOfficialPageRequestPolicy(page, "support.upwork.com");
  assert.deepEqual(calls, [["interception", true], ["listener", "request"]]);
  assert.equal(listeners.length, 1);

  const request = (url) => ({
    url: () => url,
    continue: async () => { calls.push(["continue", url]); },
    abort: async (reason) => { calls.push(["abort", reason, url]); },
  });
  listeners[0](request("https://support.upwork.com/hc/en-us/articles/terms"));
  listeners[0](request("https://cdn.example.net/tracker.js"));
  listeners[0](request("http://support.upwork.com/redirect"));
  await new Promise((resolve) => setImmediate(resolve));

  assert.ok(calls.some((call) => call[0] === "continue" && call[1] === "https://support.upwork.com/hc/en-us/articles/terms"));
  assert.ok(calls.some((call) => call[0] === "abort" && call[2] === "https://cdn.example.net/tracker.js"));
  assert.ok(calls.some((call) => call[0] === "abort" && call[2] === "http://support.upwork.com/redirect"));
});

test("official-page qualification requires an exact true opt-in", () => {
  assert.equal(isOfficialPageReaderEgressQualified(undefined), false);
  assert.equal(isOfficialPageReaderEgressQualified(""), false);
  assert.equal(isOfficialPageReaderEgressQualified("false"), false);
  assert.equal(isOfficialPageReaderEgressQualified("TRUE"), false);
  assert.equal(isOfficialPageReaderEgressQualified(" true "), false);
  assert.equal(isOfficialPageReaderEgressQualified("true"), true);
});

test("Wrangler keeps official-page reading disabled by default", () => {
  const config = readFileSync(new URL("../wrangler.toml", import.meta.url), "utf8");
  assert.match(config, /^OFFICIAL_PAGE_READER_EGRESS_QUALIFIED = "false"$/m);
});

test("multi-host search policy permits only the explicitly listed Google origins", () => {
  const allowed = ["google.com", "www.google.com"];
  assert.equal(isAllowedOfficialPageRequestUrl("https://www.google.com/search?q=jarvis", allowed), true);
  assert.equal(isAllowedOfficialPageRequestUrl("https://google.com/search?q=jarvis", allowed), true);
  assert.equal(isAllowedOfficialPageRequestUrl("https://accounts.google.com/", allowed), false);
  assert.equal(isAllowedOfficialPageRequestUrl("https://google.evil.example/", allowed), false);
  assert.deepEqual(officialPageBrowserGuardrails(allowed), {
    allowedDomains: ["google.com", "www.google.com"],
  });
});

test("public egress address policy accepts ordinary global IPv4 and IPv6", () => {
  for (const address of ["8.8.8.8", "1.1.1.1", "93.184.216.34", "2001:4860:4860::8888", "2606:4700:4700::1111"]) {
    assert.equal(isPublicEgressAddress(address), true, address);
  }
});

test("public egress address policy rejects private, local, shared, reserved and documentation IPv4", () => {
  for (const address of [
    "0.0.0.0", "10.0.0.1", "100.64.0.1", "100.127.255.254", "127.0.0.1",
    "169.254.1.1", "172.16.0.1", "172.31.255.254", "192.0.0.1", "192.0.2.1",
    "192.31.196.1", "192.52.193.1", "192.88.99.1", "192.168.1.1", "192.175.48.1", "198.18.0.1", "198.19.255.254",
    "198.51.100.1", "203.0.113.1", "224.0.0.1", "240.0.0.1", "255.255.255.255",
    "01.2.3.4", "256.1.1.1", "1.2.3",
  ]) {
    assert.equal(isPublicEgressAddress(address), false, address);
  }
});

test("DNS answer sets fail closed when empty or when any A/AAAA answer is unsafe", () => {
  assert.equal(areAllPublicEgressAddresses([]), false);
  assert.equal(areAllPublicEgressAddresses(["8.8.8.8", "2001:4860:4860::8888"]), true);
  assert.equal(areAllPublicEgressAddresses(["8.8.8.8", "127.0.0.1"]), false);
  assert.equal(areAllPublicEgressAddresses(["2001:4860:4860::8888", "fe80::1"]), false);
});

test("public egress address policy rejects non-global and special-purpose IPv6", () => {
  for (const address of [
    "::", "::1", "::ffff:192.0.2.1", "fc00::1", "fd12:3456::1",
    "fe80::1", "ff02::1", "64:ff9b::808:808", "2001::1", "2001:db8::1",
    "2002:0808:0808::1", "3fff::1", "5f00::1", "2620:4f:8000::1", "2001:4860::1%eth0",
    "not-an-ip", "2001:4860:4860::gggg", "2001:4860:4860::1::2",
  ]) {
    assert.equal(isPublicEgressAddress(address), false, address);
  }
});
