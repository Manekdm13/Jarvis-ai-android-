# Official-page egress service deployment

This service is a security boundary, not a general-purpose proxy. Do not expose port 8787 publicly.

## Requirements

- A dedicated Linux VM with Docker Engine and Docker Compose v2.
- A host firewall with iptables/ip6tables and Docker's `DOCKER-USER` chain.
- A Cloudflare Tunnel hostname protected by a Cloudflare Access **Service Auth** application.
- Node 22 image reviewed and preferably digest-pinned. Set `NODE_IMAGE` to the exact image reference.
- One service instance only. The nonce replay cache is process-local and the service rejects requests signed before process startup; do not run multiple replicas behind a load balancer without a shared replay store.

## 1. Prepare secrets

From this directory:

```sh
mkdir -p secrets
umask 077
openssl rand -hex 32 > secrets/egress_hmac_secret
chmod 600 secrets/egress_hmac_secret
```

Use the exact same 64-character secret as the Cloudflare Worker secret `OFFICIAL_PAGE_EGRESS_HMAC_SECRET`. Do not commit the secret file.

## 2. Create the network before starting the service

Set `NODE_IMAGE` to a reviewed Node 22 image reference (preferably `node:22-alpine@sha256:<verified-digest>`).

```sh
export NODE_IMAGE='node:22-alpine@sha256:<verified-digest>'
docker compose -f deploy/compose.yaml create
sudo install -m 0750 deploy/install-firewall.sh /usr/local/sbin/jarvis-egress-firewall
sudo /usr/local/sbin/jarvis-egress-firewall
docker compose -f deploy/compose.yaml up -d
```

The container publishes port 8787 on loopback only. The firewall script must succeed before the service is started. It restricts this Docker bridge to DNS on UDP/TCP 53 to 1.1.1.1 and 1.0.0.1, and HTTPS on TCP 443 to public destinations; all other egress is denied. IPv6 egress is limited to global-unicast TCP 443 after special-purpose ranges are dropped.

Review the script against the VM's actual Docker bridge and firewall before running it. Install equivalent persistent rules with the host's firewall persistence mechanism before enabling automatic container restarts. Do not start the container if the firewall is absent.

## 3. Configure Cloudflare Tunnel and Access

Create a Cloudflare Tunnel on the VM and route a dedicated hostname (for example `egress.example.com`) to:

```
http://127.0.0.1:8787
```

Create a Cloudflare Access application for that hostname and require a **Service Auth** policy. Create a service token for the JARVIS Worker only. Do not expose a public bypass policy. The tunnel should be the only ingress route; the VM firewall must not publish 8787 to the public interface.

Set these Worker secrets:

```sh
npx wrangler secret put OFFICIAL_PAGE_EGRESS_HMAC_SECRET
npx wrangler secret put OFFICIAL_PAGE_EGRESS_ACCESS_CLIENT_ID
npx wrangler secret put OFFICIAL_PAGE_EGRESS_ACCESS_CLIENT_SECRET
```

Set the Worker variable `OFFICIAL_PAGE_EGRESS_URL` to the full HTTPS URL ending in `/v1/read`. The Access service token and HMAC secret must be stored as secrets, never vars or committed files.

## 4. Verify before qualification

```sh
curl --fail https://egress.example.com/healthz
```

This health response only confirms process readiness; it does not qualify the egress boundary. Run the live qualification script from an authorized environment with positive and negative test fixtures configured. Inspect the VM firewall rules and confirm that no other container or host process shares the egress bridge.

## Operational controls

- Keep one replica until replay protection is moved to a shared durable store.
- Rotate the HMAC and Access service token together; update the Worker and host secret atomically, then restart the service.
- Keep the VM patched and the Node image digest pinned. Rebuild and requalify after base-image updates.
- Monitor structured logs. They contain request ID, hostname, outcome, byte count, and duration only; they must not contain URLs, query strings, bodies, or secrets.
- Back up deployment configuration, not secrets. Store secrets in the host's secret-management mechanism with root-only access.
- The official-page reader remains disabled until firewall inspection, Access policy verification, and live negative tests pass. Do not set `OFFICIAL_PAGE_READER_EGRESS_QUALIFIED` true based only on unit tests.
