# JARVIS resolver-pinned official-page egress service

**Status (2026-12-24): staging-only implementation.** The Node.js service is being moved behind a dedicated Cloudflare Workers VPC Service and short-lived Cloudflare OIDC identity. It is not deployed. The production official-page reader remains disabled. Do not use the existing gateway Preview as staging, do not expose this service publicly, and do not create a persistent VM or paid resource for this branch.

## Security architecture

- A dedicated staging Worker obtains a short-lived Cloudflare OIDC JWT from its `oidc_tokens` binding.
- The private Node API validates the JWT signature against the Cloudflare account JWKS, pins `alg=ES256`, checks the exact account issuer and unique audience, requires the exact `worker:<WORKER_ID>` subject, and rejects any token whose `execution` claim is not `deployed`.
- JWKS and page lookups use RFC 1035 DNS wire-format DoH POSTs to `cloudflare-dns.com`, pinned to fixed bootstrap IPs with TLS SNI and certificate verification. The resolver validates response IDs, question sections, answer records, CNAME chains, and complete A/AAAA sets; it never calls the operating-system DNS resolver.
- Each request carries a fresh 128-bit hexadecimal nonce. The durable nonce journal retains entries for six minutes, exceeding the five-minute OIDC token lifetime.
- The Node listener uses HTTPS with mandatory client-certificate authentication (mTLS), pins the expected client certificate SHA-256 fingerprint, binds to `127.0.0.1:8787` only, and runs as the unprivileged `jarvis-egress` account.
- The VPC Service must present the ephemeral client certificate and verify the origin certificate using the ephemeral origin CA with `verify_full` hostname checking.
- A per-UID default-deny firewall is installed before the service starts. Plaintext DNS (UDP/TCP 53) is not permitted; outbound traffic is limited to validated public HTTPS destinations.
- A temporary Cloudflare Tunnel and VPC Service will be created only by the manual staging qualification workflow. There is no public tunnel hostname or direct public listener.

## Requirements

- Node.js 26 Active LTS.
- The standalone service dependency `jose@6.3.1` (install with `npm --prefix worker/official-page-egress ci --ignore-scripts --no-audit --no-fund`).
- Linux with systemd, iptables, and ip6tables.
- A dedicated Unix account named `jarvis-egress`.
- One service instance only. The replay journal is local and durable; do not run multiple replicas behind a load balancer.

## 1. Install the service account and files

Copy `src/` to `/opt/jarvis/official-page-egress/src/`, owned by root and not writable by the service account:

```sh
sudo useradd --system --no-create-home --shell /usr/sbin/nologin jarvis-egress
sudo install -d -o root -g root -m 0755 /opt/jarvis/official-page-egress
sudo cp -a src /opt/jarvis/official-page-egress/src/
sudo chown -R root:root /opt/jarvis/official-page-egress
sudo chmod -R a-w /opt/jarvis/official-page-egress
/usr/bin/node --version  # must be Node.js 26.x
```

Install the non-secret OIDC verifier configuration only after the staging Worker is deployed and its permanent Worker ID is recorded:

```sh
sudo install -d -o root -g root -m 0700 /etc/jarvis /etc/jarvis/official-page-egress
sudo install -o root -g root -m 0600 /dev/null /etc/jarvis/official-page-egress.env
sudoedit /etc/jarvis/official-page-egress.env
```

The OIDC environment file contains only these values; it must not contain a static HMAC secret or Cloudflare Access token:

```sh
OFFICIAL_PAGE_EGRESS_OIDC_ISSUER=https://oidc.cloudflare.com/accounts/<ACCOUNT_ID>
OFFICIAL_PAGE_EGRESS_OIDC_AUDIENCE=jarvis-official-page-egress-staging
OFFICIAL_PAGE_EGRESS_OIDC_WORKER_ID=<PERMANENT_STAGING_WORKER_ID>
```

The service fails closed if any value is missing or malformed.

The service unit also loads four systemd credentials from /etc/jarvis/official-page-egress/:
- origin.crt and origin.key: Node's server certificate and private key, with SAN DNS:localhost.
- client-ca.crt: the CA that issued the one permitted VPC client certificate.
- client-cert.sha256: the lowercase SHA-256 fingerprint of that client certificate's DER bytes.

Keep the origin CA certificate (the issuer of origin.crt) separately for the Cloudflare VPC Service's certificate_authority reference. Upload the VPC client certificate and private key as a Cloudflare mTLS client certificate. Do not upload the client CA as the origin CA. Protect source files as root-owned, mode 0600; systemd copies them into its protected credential directory at service start.

The manual staging workflow generates all certificates ephemerally. Do not manually reuse a staging private key or certificate in production.

## 2. Install the per-UID firewall before starting the service

The firewall matches only the `jarvis-egress` Unix UID, drops listed special-purpose IPv4/IPv6 ranges, permits TCP 443 for validated public HTTPS destinations, and keeps all other outbound traffic blocked. The resolver itself uses pinned HTTPS DoH; no UDP/TCP port 53 exception exists.

```sh
sudo install -m 0750 deploy/install-firewall.sh /usr/local/sbin/jarvis-official-page-egress-firewall
sudo install -m 0644 deploy/jarvis-official-page-egress-firewall.service /etc/systemd/system/
sudo install -m 0644 deploy/jarvis-official-page-egress.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now jarvis-official-page-egress-firewall.service
```

Review the firewall script against the host's actual iptables/ip6tables backend before enabling it. Confirm owner rules match `id -u jarvis-egress`.

## 3. Start the loopback-only HTTPS+mTLS service

```sh
sudo systemctl enable --now jarvis-official-page-egress.service
sudo systemctl status jarvis-official-page-egress.service
```

A local health check must use HTTPS, trust the origin CA, and present the exact pinned client certificate and key. For example, from a protected staging shell that has those test credentials:

```sh
curl --fail --resolve localhost:8787:127.0.0.1 \\
  --cacert ./origin-ca.crt --cert ./vpc-client.crt --key ./vpc-client.key \\
  https://localhost:8787/healthz
```

The service binds to `127.0.0.1:8787` only. Do not change `HOST` to `0.0.0.0` or create a public firewall opening for port 8787. The VPC Service and tunnel configuration are not yet provisioned.

## 4. Qualification status

The previous direct HMAC/Access qualification script is retired. It must not be used. The isolated staging workflow will replace it with a Worker-facing qualification harness that tests exact deployed Worker identity and Preview rejection, invalid issuer/audience/subject/signature/expiry, nonce replay, private IPv4/IPv6 and mixed A/AAAA RRsets, DNS rebinding, TLS mismatch, redirects, content-size and timeout bounds, loopback-only ingress, tunnel reachability, and cleanup of temporary resources.

A successful `/healthz` response confirms process readiness only; it does not qualify the security boundary.

## Operational controls

- Never log OIDC bearer tokens, full URLs, query strings, or request bodies.
- Keep one replica until replay protection is moved to a shared transactional store.
- Keep Node 26.x patched and rerun all tests and live negative qualification after runtime or firewall changes.
- Keep the production reader disabled until persistent-host, firewall, VPC, OIDC, and all live negative tests are independently reviewed.
