import test from "node:test";
import assert from "node:assert/strict";
import { isPublicAddress, areAllPublicAddresses } from "../official-page-egress/src/ip-policy.mjs";
import { resolveValidatedAddresses } from "../official-page-egress/src/dns-policy.mjs";

test("accepts ordinary global IPv4 and IPv6 unicast addresses", () => {
  for (const ip of ["1.1.1.1", "8.8.8.8", "93.184.216.34", "2001:4860:4860::8888", "2606:4700:4700::1111"]) {
    assert.equal(isPublicAddress(ip), true, ip);
  }
});

test("rejects non-global IPv4 and special-purpose ranges", () => {
  for (const ip of [
    "0.0.0.0", "10.0.0.1", "100.64.0.1", "127.0.0.1", "169.254.1.1",
    "172.16.0.1", "192.0.0.1", "192.0.2.1", "192.31.196.1", "192.52.193.1", "192.88.99.1", "192.168.1.1", "192.175.48.1",
    "198.18.0.1", "198.51.100.1", "203.0.113.1", "224.0.0.1", "240.0.0.1",
    "255.255.255.255", "01.2.3.4", "256.1.1.1", "1.2.3",
  ]) assert.equal(isPublicAddress(ip), false, ip);
});

test("rejects non-global IPv6, mapped, transition, documentation and malformed addresses", () => {
  for (const ip of [
    "::", "::1", "::ffff:8.8.8.8", "fc00::1", "fd12::1", "fe80::1", "ff02::1",
    "64:ff9b::808:808", "2001::1", "2001:db8::1", "2002:0808:0808::1",
    "3fff::1", "5f00::1", "2620:4f:8000::1", "2001:4860::1%eth0", "2001:4860:4860::gggg", "2001::1::2", "not-an-ip",
  ]) assert.equal(isPublicAddress(ip), false, ip);
});

test("an RRset is accepted only when non-empty and every answer is public", () => {
  assert.equal(areAllPublicAddresses([]), false);
  assert.equal(areAllPublicAddresses(["8.8.8.8", "2001:4860:4860::8888"]), true);
  assert.equal(areAllPublicAddresses(["8.8.8.8", "127.0.0.1"]), false);
  assert.equal(areAllPublicAddresses(["2001:4860:4860::8888", "fe80::1"]), false);
});

test("DNS resolver rejects mixed public/private A and AAAA records", async () => {
  const resolver = {
    resolve4: async () => ["8.8.8.8"],
    resolve6: async () => ["fd00::1"],
  };
  await assert.rejects(resolveValidatedAddresses("example.com", resolver), /unsafe|non-public/i);
});

test("DNS resolver accepts an absent address family only when the other family is public", async () => {
  const resolver = {
    resolve4: async () => ["93.184.216.34"],
    resolve6: async () => { const error = new Error("no AAAA records"); error.code = "ENODATA"; throw error; },
  };
  const result = await resolveValidatedAddresses("example.com", resolver);
  assert.deepEqual(result, [{ address: "93.184.216.34", family: 4 }]);
});

test("DNS resolver fails closed for empty answers, NXDOMAIN and resolver failures", async () => {
  await assert.rejects(resolveValidatedAddresses("example.com", {
    resolve4: async () => [], resolve6: async () => { const e = new Error(); e.code = "ENODATA"; throw e; },
  }), /empty|no public/i);
  await assert.rejects(resolveValidatedAddresses("example.com", {
    resolve4: async () => { const e = new Error(); e.code = "ENOTFOUND"; throw e; },
    resolve6: async () => { const e = new Error(); e.code = "ENODATA"; throw e; },
  }));
  await assert.rejects(resolveValidatedAddresses("example.com", {
    resolve4: async () => { const e = new Error(); e.code = "ESERVFAIL"; throw e; },
    resolve6: async () => { const e = new Error(); e.code = "ENODATA"; throw e; },
  }));
});
