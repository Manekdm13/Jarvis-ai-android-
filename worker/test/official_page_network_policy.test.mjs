import test from "node:test";
import assert from "node:assert/strict";
import {
  installOfficialPageRequestPolicy,
  isAllowedOfficialPageRequestUrl,
  officialPageBrowserGuardrails,
  OFFICIAL_PAGE_READER_EGRESS_QUALIFIED,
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


test("official page reader remains fail-closed until resolver-aware egress is qualified", () => {
  assert.equal(OFFICIAL_PAGE_READER_EGRESS_QUALIFIED, false);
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
