import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const script = readFileSync(new URL("../official-page-egress/deploy/install-firewall.sh", import.meta.url), "utf8");

test("IPv4 egress chain has no broad established-connection bypass", () => {
  assert.doesNotMatch(script, /--ctstate\s+ESTABLISHED(?:,RELATED)?/);
  assert.match(script, /iptables -A "\$CHAIN4" -d "\$resolver" -p udp --dport 53 -j ACCEPT/);
  assert.match(script, /iptables -A "\$CHAIN4" -d "\$resolver" -p tcp --dport 53 -j ACCEPT/);
  assert.match(script, /iptables -A "\$CHAIN4" -p tcp --dport 443 -j ACCEPT/);

  const deny = script.indexOf('iptables -A "$CHAIN4" -d "$cidr" -j DROP');
  const dns = script.indexOf('for resolver in "${DNS_RESOLVERS[@]}"');
  const https = script.indexOf('iptables -A "$CHAIN4" -p tcp --dport 443 -j ACCEPT');
  const finalDrop = script.indexOf('iptables -A "$CHAIN4" -j DROP');
  assert.ok(deny >= 0 && deny < dns, "special-purpose IPv4 drops must precede DNS permits");
  assert.ok(dns < https, "DNS permits must precede the HTTPS permit");
  assert.ok(https < finalDrop, "the IPv4 default-deny rule must follow explicit permits");
});

test("IPv6 egress chain has no broad established-connection bypass", () => {
  assert.doesNotMatch(script, /--ctstate\s+ESTABLISHED(?:,RELATED)?/);
  assert.match(script, /ip6tables -A "\$CHAIN6" -d 2000::\/3 -p tcp --dport 443 -j ACCEPT/);

  const deny = script.indexOf('ip6tables -A "$CHAIN6" -d "$cidr" -j DROP');
  const https = script.indexOf('ip6tables -A "$CHAIN6" -d 2000::/3 -p tcp --dport 443 -j ACCEPT');
  const finalDrop = script.indexOf('ip6tables -A "$CHAIN6" -j DROP');
  assert.ok(deny >= 0 && deny < https, "special-purpose IPv6 drops must precede the HTTPS permit");
  assert.ok(https < finalDrop, "the IPv6 default-deny rule must follow the HTTPS permit");
});
