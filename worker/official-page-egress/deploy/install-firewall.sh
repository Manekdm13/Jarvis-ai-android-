#!/usr/bin/env bash
set -euo pipefail

SERVICE_USER="${JARVIS_EGRESS_USER:-jarvis-egress}"
DNS_SERVERS="${JARVIS_EGRESS_DNS_SERVERS:-1.1.1.1,1.0.0.1}"
IFS=',' read -r -a DNS_RESOLVERS <<< "$DNS_SERVERS"
if ((${#DNS_RESOLVERS[@]} < 1 || ${#DNS_RESOLVERS[@]} > 4)); then
  echo "Configure one to four trusted IPv4 DNS resolvers." >&2
  exit 1
fi
for resolver in "${DNS_RESOLVERS[@]}"; do
  [[ "$resolver" =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}$ ]] || {
    echo "Invalid IPv4 DNS resolver: $resolver" >&2
    exit 1
  }
done
CHAIN4="JARVIS_EGRESS_OUT"
CHAIN6="JARVIS_EGRESS6_OUT"

id "$SERVICE_USER" >/dev/null 2>&1 || {
  echo "Required unprivileged service user '$SERVICE_USER' does not exist." >&2
  exit 1
}
command -v iptables >/dev/null
command -v ip6tables >/dev/null

iptables -N "$CHAIN4" 2>/dev/null || true
iptables -F "$CHAIN4"
iptables -C OUTPUT -m owner --uid-owner "$SERVICE_USER" -j "$CHAIN4" 2>/dev/null || \
  iptables -I OUTPUT 1 -m owner --uid-owner "$SERVICE_USER" -j "$CHAIN4"

for cidr in \
  0.0.0.0/8 10.0.0.0/8 100.64.0.0/10 127.0.0.0/8 169.254.0.0/16 \
  172.16.0.0/12 192.0.0.0/24 192.0.2.0/24 192.88.99.0/24 \
  192.168.0.0/16 198.18.0.0/15 198.51.100.0/24 203.0.113.0/24 \
  224.0.0.0/4 240.0.0.0/4; do
  iptables -A "$CHAIN4" -d "$cidr" -j DROP
done
iptables -A "$CHAIN4" -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT
for resolver in "${DNS_RESOLVERS[@]}"; do
  iptables -A "$CHAIN4" -d "$resolver" -p udp --dport 53 -j ACCEPT
  iptables -A "$CHAIN4" -d "$resolver" -p tcp --dport 53 -j ACCEPT
done
iptables -A "$CHAIN4" -p tcp --dport 443 -j ACCEPT
iptables -A "$CHAIN4" -j DROP

ip6tables -N "$CHAIN6" 2>/dev/null || true
ip6tables -F "$CHAIN6"
ip6tables -C OUTPUT -m owner --uid-owner "$SERVICE_USER" -j "$CHAIN6" 2>/dev/null || \
  ip6tables -I OUTPUT 1 -m owner --uid-owner "$SERVICE_USER" -j "$CHAIN6"
for cidr in \
  ::/128 ::1/128 ::ffff:0:0/96 64:ff9b::/96 64:ff9b:1::/48 \
  100::/64 2001::/23 2001:db8::/32 2002::/16 3fff::/20 5f00::/16 \
  fc00::/7 fe80::/10 ff00::/8; do
  ip6tables -A "$CHAIN6" -d "$cidr" -j DROP
done
ip6tables -A "$CHAIN6" -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT
ip6tables -A "$CHAIN6" -d 2000::/3 -p tcp --dport 443 -j ACCEPT
ip6tables -A "$CHAIN6" -j DROP

echo "JARVIS official-page egress firewall installed for UID $(id -u "$SERVICE_USER")."
