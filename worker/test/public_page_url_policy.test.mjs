import test from "node:test";
import assert from "node:assert/strict";
import {
  googleSearchBrowserGuardrails,
  isAllowedGoogleSearchRequestUrl,
  isAllowedPublicPageRequestUrl,
  isAllowedPublicPageRequestUrlForHost,
  isAllowedPublicPageNavigationUrlForHost,
  isPublicPageEgressQualified,
  publicPageBrowserGuardrails,
} from "../src/public_page_url_policy.ts";

test("allows normal public HTTPS hosts on the default port", () => {
  assert.equal(isAllowedPublicPageRequestUrl("https://example.com/research?q=1"), true);
  assert.equal(isAllowedPublicPageRequestUrl("https://sub.example.co.uk/path"), true);
  assert.equal(isAllowedPublicPageRequestUrl("https://example.com:443/path"), true);
});

test("allows browser-local non-network schemes without opening a socket", () => {
  assert.equal(isAllowedPublicPageRequestUrl("about:blank"), true);
  assert.equal(isAllowedPublicPageRequestUrl("data:text/plain,hello"), true);
  assert.equal(isAllowedPublicPageRequestUrl("blob:https://example.com/id"), true);
});

test("rejects plaintext, credential-bearing and nonstandard-port URLs", () => {
  assert.equal(isAllowedPublicPageRequestUrl("http://example.com"), false);
  assert.equal(isAllowedPublicPageRequestUrl("https://user:pass@example.com"), false);
  assert.equal(isAllowedPublicPageRequestUrl("https://example.com:8443"), false);
  assert.equal(isAllowedPublicPageRequestUrl("ftp://example.com/file"), false);
  assert.equal(isAllowedPublicPageRequestUrl("file:///etc/passwd"), false);
});

test("rejects private and unusual IP literal encodings", () => {
  for (const host of [
    "127.0.0.1", "127.1", "10.0.0.1", "172.16.0.1", "192.168.1.1",
    "169.254.169.254", "0x7f000001", "2130706433", "0177.0.0.1",
    "0x7f.0.0.1", "127.0x0.0.1", "service.0x7f",
    "[::1]", "[fe80::1]", "[::ffff:127.0.0.1]",
  ]) {
    assert.equal(isAllowedPublicPageRequestUrl("https://" + host + "/"), false, host);
  }
});

test("rejects localhost, private and special-use DNS suffixes", () => {
  for (const host of [
    "localhost", "localhost.", "service.localhost", "router.local",
    "db.internal", "testbox.test", "fake.invalid", "example.example",
    "secret.onion", "printer.lan", "service.home.arpa", "metadata.google.internal",
    "127.0.0.1.nip.io", "169.254.169.254.sslip.io", "127.0.0.1.xip.io",
    "127.0.0.1.localtest.me", "127.0.0.1.lvh.me", "127.0.0.1.vcap.me",
    "127.0.0.1.traefik.me", "singlelabel",
  ]) {
    assert.equal(isAllowedPublicPageRequestUrl("https://" + host + "/"), false, host);
  }
});

test("rejects malformed host labels and unsupported schemes", () => {
  assert.equal(isAllowedPublicPageRequestUrl("https://bad..example.com/"), false);
  assert.equal(isAllowedPublicPageRequestUrl("https://-bad.example.com/"), false);
  assert.equal(isAllowedPublicPageRequestUrl("javascript:alert(1)"), false);
  assert.equal(isAllowedPublicPageRequestUrl("not a URL"), false);
});

test("page navigation, redirects and subresources must use the exact original host", () => {
  assert.equal(isAllowedPublicPageRequestUrlForHost("https://news.example.com/article", "news.example.com"), true);
  assert.equal(isAllowedPublicPageRequestUrlForHost("https://news.example.com/image.png", "news.example.com"), true);
  assert.equal(isAllowedPublicPageRequestUrlForHost("https://www.news.example.com/article", "news.example.com"), false);
  assert.equal(isAllowedPublicPageRequestUrlForHost("https://example.com/article", "news.example.com"), false);
  assert.equal(isAllowedPublicPageRequestUrlForHost("http://news.example.com/article", "news.example.com"), false);
  assert.equal(isAllowedPublicPageRequestUrlForHost("https://127.0.0.1/article", "news.example.com"), false);
  assert.equal(isAllowedPublicPageRequestUrlForHost("about:blank", "news.example.com"), true);
});

test("completed page navigation must finish on public HTTPS at the exact host", () => {
  assert.equal(isAllowedPublicPageNavigationUrlForHost("https://news.example.com/article", "news.example.com"), true);
  assert.equal(isAllowedPublicPageNavigationUrlForHost("https://other.example.com/article", "news.example.com"), false);
  assert.equal(isAllowedPublicPageNavigationUrlForHost("about:blank", "news.example.com"), false);
  assert.equal(isAllowedPublicPageNavigationUrlForHost("data:text/html,hello", "news.example.com"), false);
  assert.equal(isAllowedPublicPageNavigationUrlForHost("blob:https://news.example.com/id", "news.example.com"), false);
});

test("Browser Run source guardrails contain only the exact target hostname", () => {
  assert.deepEqual(
    publicPageBrowserGuardrails("https://news.example.com/article"),
    {
      allowedDomains: ["news.example.com"],
      allowedDomainSets: [],
    },
  );
});

test("Google search browser is restricted to named Google-owned origins, with no wildcard or domain set", () => {
  assert.deepEqual(googleSearchBrowserGuardrails(), {
    allowedDomains: ["www.google.com", "google.com", "www.gstatic.com", "ssl.gstatic.com", "fonts.gstatic.com"],
    allowedDomainSets: [],
  });
  assert.equal(isAllowedGoogleSearchRequestUrl("https://www.google.com/search?q=jarvis"), true);
  assert.equal(isAllowedGoogleSearchRequestUrl("https://www.gstatic.com/recaptcha/"), true);
  assert.equal(isAllowedGoogleSearchRequestUrl("https://maps.google.com/"), false);
  assert.equal(isAllowedGoogleSearchRequestUrl("https://evil.example/"), false);
  assert.equal(isAllowedGoogleSearchRequestUrl("http://www.google.com/"), false);
});

test("DNS rebinding is not claimed to be solved by hostname parsing; unqualified page egress remains disabled", () => {
  // A public-looking DNS name is syntactically indistinguishable here even if
  // its DNS answer changes later. Network-layer proof is a separate gate.
  assert.equal(isAllowedPublicPageRequestUrl("https://rebind-controlled.example.org/"), true);
  assert.equal(isPublicPageEgressQualified(undefined), false);
  assert.equal(isPublicPageEgressQualified("false"), false);
  assert.equal(isPublicPageEgressQualified("TRUE"), false);
  assert.equal(isPublicPageEgressQualified("true"), true);
});

test("does not create Browser Run guardrails for unsafe target URLs", () => {
  assert.throws(() => publicPageBrowserGuardrails("http://example.com"));
  assert.throws(() => publicPageBrowserGuardrails("https://127.0.0.1"));
});
