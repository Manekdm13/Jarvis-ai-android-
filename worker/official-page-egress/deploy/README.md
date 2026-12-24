> **Status (2026-12-24): deferred architecture.** This standalone Node.js 26 service is retained as a future, stronger resolver-pinned option. It is **not required** for the approved initial free-first Cloudflare Worker architecture, which uses `worker/src/official_page_worker_egress.ts`. Do not provision a VM, domain, Cloudflare Tunnel, or Access application for the initial path. The Worker path is platform-guarded, not caller-pinned: DNS preflight checks all A/AAAA answers, while deployed Cloudflare global Fetch enforces its own private/internal destination protections at connection time. The reader remains disabled by default. Only the exact Worker variable `OFFICIAL_PAGE_READER_EGRESS_QUALIFIED="true"` opts in after deployed negative qualification is reviewed; `worker/wrangler.toml` defaults it to `"false"`.

# Official-page egress service deployment

This is a dedicated, non-root Node.js service, not a general-purpose proxy. It must not be exposed directly to the public internet.

## Requirements

- A dedicated Linux VM with Node.js 26 Active LTS, systemd, iptables, and ip6tables.
- A Cloudflare Tunnel hostname protected by a Cloudflare Access **Service Auth** application.
- A dedicated Unix account named `jarvis-egress`.
- One service instance only. Nonce replay state is persisted in the systemd-managed `/var/lib/jarvis-egress` state directory and fsynced before a request is executed. Do not run multiple replicas behind a load balancer without a shared transactional replay store.

## 1. Install the service account and files

Copy this directory's `src/` to `/opt/jarvis/official-page-egress/src/`, owned by root and not writable by the service account:

```sh
sudo useradd --system --no-create-home --shell /usr/sbin/nologin jarvis-egress
sudo install -d -o root -g root -m 0755 /opt/jarvis/official-page-egress
sudo cp -a src /opt/jarvis/official-page-egress/
sudo chown -R root:root /opt/jarvis/official-page-egress
sudo chmod -R a-w /opt/jarvis/official-page-egress
/usr/bin/node --version  # must be Node.js 26.x; systemd executes this exact binary
```

Generate a 32-byte HMAC secret and install it as a root-only credential:

```sh
sudo install -d -o root -g root -m 0700 /etc/jarvis
openssl rand -hex 32 | sudo tee /etc/jarvis/egress_hmac_secret >/dev/null
sudo chown root:root /etc/jarvis/egress_hmac_secret
sudo chmod 0600 /etc/jarvis/egress_hmac_secret
```

Use the exact same 64-character value for the Worker secret `OFFICIAL_PAGE_EGRESS_HMAC_SECRET`. Do not commit the secret or place it in an environment variable.

## 2. Install the per-UID firewall before starting the service

The firewall matches only the `jarvis-egress` Unix UID. It permits DNS only to 1.1.1.1 and 1.0.0.1, permits outbound TCP 443 only to public destinations, drops listed special-purpose IPv4/IPv6 ranges, and drops all other outbound traffic for that UID. The IPv4 chain has one narrowly scoped loopback exception for ACK-bearing TCP response packets from `127.0.0.1:8787` to `127.0.0.1` over interface `lo`; the ACK flag prevents the rule from admitting a new outbound SYN. This lets the local Cloudflare Tunnel connector receive replies without allowing the service to open arbitrary loopback connections. The exception is installed before the `127.0.0.0/8` deny rule. It deliberately has **no broad ESTABLISHED/RELATED accept rule**: every outbound packet must continue to match the explicit DNS, HTTPS, or listener-response rules, including packets belonging to an already-established connection. Before flushing either live chain, the installer inserts temporary per-UID DROP guards at the top of both OUTPUT chains. It removes each guard only after that address-family policy is complete; any failed command leaves that family blocked. Existing JARVIS jump rules must already be the first OUTPUT rule, otherwise the installer refuses to modify the host firewall.

```sh
sudo install -m 0750 deploy/install-firewall.sh /usr/local/sbin/jarvis-official-page-egress-firewall
sudo install -m 0644 deploy/jarvis-official-page-egress-firewall.service /etc/systemd/system/
sudo install -m 0644 deploy/jarvis-official-page-egress.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now jarvis-official-page-egress-firewall.service
```

Review the script against the host's actual iptables/ip6tables backend before enabling it. Stop the egress service before changing firewall rules. Confirm the owner rules match the numeric UID from `id -u jarvis-egress`.

## 3. Start the loopback-only service

```sh
sudo systemctl enable --now jarvis-official-page-egress.service
sudo systemctl status jarvis-official-page-egress.service
curl --fail http://127.0.0.1:8787/healthz
```

The service binds to `127.0.0.1:8787` only. Do not change `HOST` to `0.0.0.0` or create a public firewall opening for port 8787.

## 4. Configure Cloudflare Tunnel and Access

Configure a Cloudflare Tunnel hostname (for example `egress.example.com`) to route to `http://127.0.0.1:8787`. Create a Cloudflare Access application for that hostname and require a **Service Auth** policy. Create a service token exclusively for the JARVIS Worker. The tunnel is the only ingress path; the service has no public listener.

Set Worker variable `OFFICIAL_PAGE_EGRESS_URL` to the full HTTPS URL ending in `/v1/read`, and set `OFFICIAL_PAGE_EGRESS_ALLOWED_HOST` to the exact hostname only (for example `egress.example.com`). The Worker validates the endpoint URL against this independently configured hostname before it creates or sends HMAC and Cloudflare Access headers; changing only the URL cannot redirect those credentials to another host. Set these Worker secrets:

```sh
npx wrangler secret put OFFICIAL_PAGE_EGRESS_HMAC_SECRET
npx wrangler secret put OFFICIAL_PAGE_EGRESS_ACCESS_CLIENT_ID
npx wrangler secret put OFFICIAL_PAGE_EGRESS_ACCESS_CLIENT_SECRET
```

The HMAC secret must match `/etc/jarvis/egress_hmac_secret`. Access token ID and secret are separate credentials. Store all three as Worker secrets, never vars. The replay nonce journal is stored in `/var/lib/jarvis-egress/nonces.jsonl` and is writable only by the service account.

## 5. Qualification

A successful `/healthz` response confirms only process readiness. It does not qualify the security boundary. Run the live qualification script from an authorized environment with controlled public and negative test fixtures configured. Independently inspect the per-UID OUTPUT firewall rules and Access Service Auth policy.

## Operational controls

- Keep one replica until replay protection is moved to a shared transactional store; the current durable nonce journal is local to this VM.
- Rotate HMAC and Access service tokens together; update host and Worker secrets atomically, then restart the service.
- Keep Node 26.x patched and re-run tests/live qualification after runtime or firewall changes.
- Logs contain request ID, hostname, outcome, byte count, and duration only; never log full URLs, query strings, bodies, or secrets.
- The firewall applies only to the dedicated service UID; never run unrelated programs as `jarvis-egress`.
- The official-page reader remains disabled until host firewall inspection, Access policy verification, and live negative tests pass.

## Live negative qualification fixtures

Run the script only after the service is deployed behind the private tunnel and Access Service Auth policy. It requires controlled DNS and HTTP fixtures; it is not a substitute for inspecting the host firewall and Access policy.

```sh
export OFFICIAL_PAGE_EGRESS_URL='https://egress.example.com/v1/read'
export OFFICIAL_PAGE_EGRESS_ALLOWED_HOST='egress.example.com'
export OFFICIAL_PAGE_EGRESS_HMAC_SECRET='[same 64-character host secret]'
export OFFICIAL_PAGE_EGRESS_ACCESS_CLIENT_ID='[service token ID]'
export OFFICIAL_PAGE_EGRESS_ACCESS_CLIENT_SECRET='[service token secret]'
export EGRESS_TEST_PUBLIC_URL='https://public-origin.yourdomain.com/health-page'
export EGRESS_TEST_MIXED_DNS_URL='https://mixed-rrset.yourdomain.com/test'
export EGRESS_TEST_CROSS_HOST_REDIRECT_URL='https://redirect-fixture.yourdomain.com/cross-host'
export EGRESS_TEST_REBIND_URL='https://rebinding-fixture.yourdomain.com/test'
node worker/official-page-egress/scripts/live-qualification.mjs
```

Replace `yourdomain.com` with a domain you control. The mixed-RRset fixture must return at least one public and one private/reserved A/AAAA answer. The redirect fixture must issue a redirect to a different hostname. The rebinding fixture must return a public address for the first A lookup and a private address for a hypothetical second lookup; the request should still succeed because the socket lookup is pinned to the first validated address and must not issue a second DNS lookup. For this test, configure both systemd resolver settings (`OFFICIAL_PAGE_EGRESS_DNS_SERVERS` and `JARVIS_EGRESS_DNS_SERVERS`) to the same trusted DNS server on a public IPv4 address; the firewall installer permits DNS only to the configured resolver list, after its special-purpose deny rules. Reload the units and rerun the firewall installer before starting the service. Restore both settings to 1.1.1.1 and 1.0.0.1 afterward. Use a controlled authoritative DNS zone and inspect its query log to confirm the expected sequence. Do not point these fixtures at real private services.
