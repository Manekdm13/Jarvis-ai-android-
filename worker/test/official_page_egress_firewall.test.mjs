import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const script = readFileSync(new URL("../official-page-egress/deploy/install-firewall.sh", import.meta.url), "utf8");

test("IPv4 egress chain has no broad established-connection bypass", () => {
  assert.doesNotMatch(script, /--ctstate\s+ESTABLISHED(?:,RELATED)?/);
  assert.match(script, /iptables -A "\$CHAIN4" -d "\$resolver" -p udp --dport 53 -j ACCEPT/);
  assert.match(script, /iptables -A "\$CHAIN4" -d "\$resolver" -p tcp --dport 53 -j ACCEPT/);
  assert.match(script, /iptables -A "\$CHAIN4" -p tcp --dport 443 -j ACCEPT/);
  assert.match(script, /\(\(10#\$octet <= 255\)\)/, "DNS resolver octets must be in the IPv4 range");

  const guard = script.indexOf('iptables -I OUTPUT 1 -m owner --uid-owner "$SERVICE_UID" -j DROP');
  const flush = script.indexOf('iptables -F "$CHAIN4"');
  const deny = script.indexOf('iptables -A "$CHAIN4" -d "$cidr" -j DROP');
  const dns = script.indexOf('iptables -A "$CHAIN4" -d "$resolver" -p udp --dport 53 -j ACCEPT');
  const https = script.indexOf('iptables -A "$CHAIN4" -p tcp --dport 443 -j ACCEPT');
  const finalDrop = script.indexOf('iptables -A "$CHAIN4" -j DROP');
  const release = script.indexOf('iptables -D OUTPUT -m owner --uid-owner "$SERVICE_UID" -j DROP');
  assert.ok(guard >= 0 && guard < flush, "temporary IPv4 DROP guard must precede flushing the active chain");
  assert.ok(deny >= 0 && deny < dns, "special-purpose IPv4 drops must precede DNS permits");
  assert.ok(dns < https, "DNS permits must precede the HTTPS permit");
  assert.ok(https < finalDrop && finalDrop < release, "the guard must remain until the complete default-deny chain is ready");
});

test("IPv4 firewall permits only loopback replies from the local egress listener", () => {
  const flush = script.indexOf('iptables -F "$CHAIN4"');
  const loopback = script.indexOf('iptables -A "$CHAIN4" -o lo -s 127.0.0.1/32 -d 127.0.0.1/32 -p tcp --sport 8787 --tcp-flags ACK ACK -j ACCEPT');
  const privateDrop = script.indexOf('iptables -A "$CHAIN4" -d "$cidr" -j DROP');

  assert.ok(flush >= 0 && flush < loopback, "listener reply rule must be installed in the dedicated chain");
  assert.ok(loopback >= 0 && loopback < privateDrop, "narrow loopback reply must precede the 127/8 deny rule");
  assert.doesNotMatch(script, /iptables -A "\$CHAIN4" -o lo -j ACCEPT/,
    "a blanket loopback allowance would bypass the destination policy");
  assert.match(script, /--tcp-flags ACK ACK/,
    "the loopback exception must reject new outbound SYN packets");
  assert.match(script, /iptables -A "\$CHAIN4" -j DROP/,
    "all traffic not explicitly permitted must still reach the default DROP");
});

test("IPv6 egress chain has no broad established-connection bypass", () => {
  assert.doesNotMatch(script, /--ctstate\s+ESTABLISHED(?:,RELATED)?/);
  assert.match(script, /ip6tables -A "\$CHAIN6" -d 2000::\/3 -p tcp --dport 443 -j ACCEPT/);

  const guard = script.indexOf('ip6tables -I OUTPUT 1 -m owner --uid-owner "$SERVICE_UID" -j DROP');
  const flush = script.indexOf('ip6tables -F "$CHAIN6"');
  const deny = script.indexOf('ip6tables -A "$CHAIN6" -d "$cidr" -j DROP');
  const https = script.indexOf('ip6tables -A "$CHAIN6" -d 2000::/3 -p tcp --dport 443 -j ACCEPT');
  const finalDrop = script.indexOf('ip6tables -A "$CHAIN6" -j DROP');
  const release = script.indexOf('ip6tables -D OUTPUT -m owner --uid-owner "$SERVICE_UID" -j DROP');
  assert.ok(guard >= 0 && guard < flush, "temporary IPv6 DROP guard must precede flushing the active chain");
  assert.ok(deny >= 0 && deny < https, "special-purpose IPv6 drops must precede the HTTPS permit");
  assert.ok(https < finalDrop && finalDrop < release, "the guard must remain until the complete default-deny chain is ready");
});

test("interrupted guard state and unexpected existing hook order are rejected before mutation", () => {
  assert.match(script, /An existing fail-closed DROP guard is present; inspect the firewall before retrying/);
  assert.match(script, /Existing \$\{?chain\}? owner jump is not the first OUTPUT rule|Existing \$chain owner jump is not the first OUTPUT rule/);
  const inspect = script.indexOf('HAD4="$(existing_jump_state iptables "$CHAIN4")"');
  const inspect6 = script.indexOf('HAD6="$(existing_jump_state ip6tables "$CHAIN6")"');
  const guard4 = script.indexOf('iptables -I OUTPUT 1 -m owner --uid-owner "$SERVICE_UID" -j DROP');
  assert.ok(inspect >= 0 && inspect < inspect6 && inspect6 < guard4, "both hook positions must be validated before firewall mutation");
});


import { spawnSync } from "node:child_process";
import { mkdir, mkdtemp, readFile, rm, writeFile, chmod } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

const firewallScriptPath = fileURLToPath(new URL("../official-page-egress/deploy/install-firewall.sh", import.meta.url));

async function runFirewallInstaller({ failOn = "" } = {}) {
  const directory = await mkdtemp(join(tmpdir(), "jarvis-egress-firewall-"));
  const bin = join(directory, "bin");
  const log = join(directory, "commands.log");
  await mkdir(bin);
  const idScript = `#!/bin/sh
if [ "\${1:-}" = "-u" ]; then
  printf '4242\\n'
fi
exit 0
`;
  const commandScript = `#!/bin/sh
set -eu
name="\${0##*/}"
printf '%s %s\\n' "$name" "$*" >> "$JARVIS_TEST_LOG"
if [ "\${1:-}" = "-S" ] && [ "\${2:-}" = "OUTPUT" ]; then
  case "$name" in
    iptables) printf '%s\\n' "\${JARVIS_TEST_IPV4_RULES:-}" ;;
    ip6tables) printf '%s\\n' "\${JARVIS_TEST_IPV6_RULES:-}" ;;
  esac
  exit 0
fi
if [ "\${1:-}" = "-C" ] && [ "\${2:-}" = "OUTPUT" ]; then
  exit 1
fi
if [ -n "\${JARVIS_TEST_FAIL_ON:-}" ] && [ "$*" = "$JARVIS_TEST_FAIL_ON" ]; then
  exit 42
fi
exit 0
`;
  await writeFile(join(bin, "id"), idScript);
  await writeFile(join(bin, "iptables"), commandScript);
  await writeFile(join(bin, "ip6tables"), commandScript);
  await Promise.all(["id", "iptables", "ip6tables"].map((name) => chmod(join(bin, name), 0o755)));
  const result = spawnSync("bash", [firewallScriptPath], {
    encoding: "utf8",
    timeout: 10_000,
    env: {
      ...process.env,
      PATH: bin + ":" + (process.env.PATH || "/usr/bin:/bin"),
      JARVIS_TEST_LOG: log,
      JARVIS_TEST_FAIL_ON: failOn,
      JARVIS_EGRESS_USER: "jarvis-test",
      JARVIS_EGRESS_DNS_SERVERS: "1.1.1.1,1.0.0.1",
    },
  });
  const commands = await readFile(log, "utf8").catch(() => "");
  return {
    status: result.status,
    error: result.error?.message || null,
    stdout: result.stdout || "",
    stderr: result.stderr || "",
    commands,
    cleanup: () => rm(directory, { recursive: true, force: true }),
  };
}

test("firewall installer keeps both DROP guards when IPv4 policy installation fails", async () => {
  const run = await runFirewallInstaller({
    failOn: "-A JARVIS_EGRESS_OUT -d 0.0.0.0/8 -j DROP",
  });
  try {
    assert.equal(run.error, null);
    assert.notEqual(run.status, 0);
    assert.match(run.commands, /iptables -I OUTPUT 1 -m owner --uid-owner 4242 -j DROP/);
    assert.match(run.commands, /ip6tables -I OUTPUT 1 -m owner --uid-owner 4242 -j DROP/);
    assert.doesNotMatch(run.commands, /iptables -D OUTPUT -m owner --uid-owner 4242 -j DROP/);
    assert.doesNotMatch(run.commands, /ip6tables -D OUTPUT -m owner --uid-owner 4242 -j DROP/);
  } finally {
    await run.cleanup();
  }
});

test("firewall installer releases IPv4 only after completion and keeps IPv6 blocked on IPv6 failure", async () => {
  const run = await runFirewallInstaller({
    failOn: "-A JARVIS_EGRESS6_OUT -d ::/128 -j DROP",
  });
  try {
    assert.equal(run.error, null);
    assert.notEqual(run.status, 0);
    assert.match(run.commands, /iptables -D OUTPUT -m owner --uid-owner 4242 -j DROP/);
    assert.doesNotMatch(run.commands, /ip6tables -D OUTPUT -m owner --uid-owner 4242 -j DROP/);
    assert.match(run.commands, /ip6tables -I OUTPUT 1 -m owner --uid-owner 4242 -j DROP/);
  } finally {
    await run.cleanup();
  }
});

test("firewall installer removes both guards after both default-deny policies are complete", async () => {
  const run = await runFirewallInstaller();
  try {
    assert.equal(run.error, null);
    assert.equal(run.status, 0, run.stderr);
    assert.match(run.commands, /iptables -D OUTPUT -m owner --uid-owner 4242 -j DROP/);
    assert.match(run.commands, /ip6tables -D OUTPUT -m owner --uid-owner 4242 -j DROP/);
  } finally {
    await run.cleanup();
  }
});


test("firewall denies all known globally reachable special-purpose IANA allocations in both families", () => {
  const ipv4 = script.slice(script.indexOf("for cidr in \\\\n  0.0.0.0/8"), script.indexOf("; do", script.indexOf("for cidr in \\\\n  0.0.0.0/8")));
  const ipv6Start = script.indexOf("for cidr in \\\\n  ::/128");
  const ipv6 = script.slice(ipv6Start, script.indexOf("; do", ipv6Start));
  for (const cidr of ["192.31.196.0/24", "192.52.193.0/24", "192.175.48.0/24"]) {
    assert.ok(ipv4.includes(cidr), "missing IPv4 deny CIDR " + cidr);
  }
  assert.ok(ipv6.includes("2620:4f:8000::/48"), "missing IPv6 AS112 deny CIDR");
});
