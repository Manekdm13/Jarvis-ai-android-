import test from "node:test";
import assert from "node:assert/strict";
import { isAllowedPublicPageRequestUrl, publicPageBrowserGuardrails } from "../src/public_page_url_policy.ts";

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

test("builds fixed Browser Run guardrails for the exact target hostname and common CDNs", () => {
  assert.deepEqual(
    publicPageBrowserGuardrails("https://news.example.com/article"),
    {
      allowedDomains: ["news.example.com", "*.news.example.com"],
      allowedDomainSets: ["common-cdns"],
    },
  );
});

test("does not create Browser Run guardrails for unsafe target URLs", () => {
  assert.throws(() => publicPageBrowserGuardrails("http://example.com"));
  assert.throws(() => publicPageBrowserGuardrails("https://127.0.0.1"));
});
