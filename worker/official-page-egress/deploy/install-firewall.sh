#!/usr/bin/env bash
set -euo pipefail

BRIDGE="${JARVIS_EGRESS_BRIDGE:-br-jarvis-egress}"
DNS1="1.1.1.1"
DNS2="1.0.0.1"

ip link show "$BRIDGE" >/dev/null 2>&1 || {
  echo "Missing Docker bridge $BRIDGE. Run 'docker compose create' first." >&2
  exit 1
}
iptables -nL DOCKER-USER >/dev/null 2>&1 || {
  echo "Docker DOCKER-USER chain is unavailable; refusing to start without the egress firewall." >&2
  exit 1
}

iptables -N JARVIS_EGRESS 2>/dev/null || true
iptables -F JARVIS_EGRESS
iptables -C DOCKER-USER -i "$BRIDGE" -j JARVIS_EGRESS 2>/dev/null || iptables -I DOCKER-USER 1 -i "$BRIDGE" -j JARVIS_EGRESS

# Return traffic only for connections initiated by the egress container.
iptables -A JARVIS_EGRESS -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT

# Conservative IPv4 special-purpose deny list (RFC 6890 / IANA registry).
for cidr in \
  0.0.0.0/8 10.0.0.0/8 100.64.0.0/10 127.0.0.0/8 169.254.0.0/16 \
  172.16.0.0/12 192.0.0.0/24 192.0.2.0/24 192.88.99.0/24 \
  192.168.0.0/16 198.18.0.0/15 198.51.100.0/24 203.0.113.0/24 \
  224.0.0.0/4 240.0.0.0/4; do
  iptables -A JARVIS_EGRESS -d "$cidr" -j DROP
done

# DNS is allowed only to the two explicitly configured public resolvers.
for resolver in "$DNS1" "$DNS2"; do
  iptables -A JARVIS_EGRESS -d "$resolver" -p udp --dport 53 -j ACCEPT
  iptables -A JARVIS_EGRESS -d "$resolver" -p tcp --dport 53 -j ACCEPT
done

# The service only needs outbound HTTPS. All other IPv4 egress is denied.
iptables -A JARVIS_EGRESS -p tcp --dport 443 -j ACCEPT
iptables -A JARVIS_EGRESS -j DROP

# IPv6: permit only global-unicast HTTPS after denying known special-purpose
# ranges. DNS is deliberately IPv4-only; A and AAAA queries use DNS1/DNS2.
ip6tables -N JARVIS_EGRESS6 2>/dev/null || true
ip6tables -F JARVIS_EGRESS6
ip6tables -C DOCKER-USER -i "$BRIDGE" -j JARVIS_EGRESS6 2>/dev/null || ip6tables -I DOCKER-USER 1 -i "$BRIDGE" -j JARVIS_EGRESS6
ip6tables -A JARVIS_EGRESS6 -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT
for cidr in \
  ::/128 ::1/128 ::ffff:0:0/96 64:ff9b::/96 64:ff9b:1::/48 \
  100::/64 2001::/23 2001:db8::/32 2002::/16 3fff::/20 \
  fc00::/7 fe80::/10 ff00::/8; do
  ip6tables -A JARVIS_EGRESS6 -d "$cidr" -j DROP
done
ip6tables -A JARVIS_EGRESS6 -d 2000::/3 -p tcp --dport 443 -j ACCEPT
ip6tables -A JARVIS_EGRESS6 -j DROP

echo "JARVIS official-page egress firewall installed on $BRIDGE."
