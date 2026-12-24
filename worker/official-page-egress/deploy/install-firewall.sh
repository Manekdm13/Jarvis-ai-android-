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
  IFS='.' read -r -a octets <<< "$resolver"
  for octet in "${octets[@]}"; do
    ((10#$octet <= 255)) || {
      echo "Invalid IPv4 DNS resolver: $resolver" >&2
      exit 1
    }
  done
done
CHAIN4="JARVIS_EGRESS_OUT"
CHAIN6="JARVIS_EGRESS6_OUT"

id "$SERVICE_USER" >/dev/null 2>&1 || {
  echo "Required unprivileged service user '$SERVICE_USER' does not exist." >&2
  exit 1
}
command -v iptables >/dev/null
command -v ip6tables >/dev/null
command -v awk >/dev/null
SERVICE_UID="$(id -u "$SERVICE_USER")"

existing_jump_state() {
  local binary="$1"
  local chain="$2"
  local rules first_rule expected guard
  rules="$("$binary" -S OUTPUT)"
  first_rule="$(awk '$1 == "-A" && $2 == "OUTPUT" { print; exit }' <<< "$rules")"
  guard="-A OUTPUT -m owner --uid-owner $SERVICE_UID -j DROP"
  if [[ "$first_rule" == "$guard" ]]; then
    echo "An existing fail-closed DROP guard is present; inspect the firewall before retrying." >&2
    return 1
  fi
  if "$binary" -C OUTPUT -m owner --uid-owner "$SERVICE_UID" -j "$chain" 2>/dev/null; then
    expected="-A OUTPUT -m owner --uid-owner $SERVICE_UID -j $chain"
    [[ "$first_rule" == "$expected" ]] || {
      echo "Existing $chain owner jump is not the first OUTPUT rule; refusing an unsafe in-place update." >&2
      return 1
    }
    printf 'present'
  else
    printf 'absent'
  fi
}

# Inspect both hook positions before changing either firewall family.
HAD4="$(existing_jump_state iptables "$CHAIN4")"
HAD6="$(existing_jump_state ip6tables "$CHAIN6")"

# Temporary owner-scoped DROP guards make every update fail closed. If any
# later command fails, the guard remains at OUTPUT position 1.
iptables -I OUTPUT 1 -m owner --uid-owner "$SERVICE_UID" -j DROP
ip6tables -I OUTPUT 1 -m owner --uid-owner "$SERVICE_UID" -j DROP

iptables -N "$CHAIN4" 2>/dev/null || true
iptables -F "$CHAIN4"
# The service must reply to the local Cloudflare Tunnel origin connection.
# Permit only TCP response packets emitted by this listener on loopback; do not
# grant the service general access to other loopback destinations or ports.
iptables -A "$CHAIN4" -o lo -s 127.0.0.1/32 -d 127.0.0.1/32 -p tcp --sport 8787 --tcp-flags ACK ACK -j ACCEPT
for cidr in \
  0.0.0.0/8 10.0.0.0/8 100.64.0.0/10 127.0.0.0/8 169.254.0.0/16 \
  172.16.0.0/12 192.0.0.0/24 192.0.2.0/24 192.31.196.0/24 \
  192.52.193.0/24 192.88.99.0/24 192.168.0.0/16 192.175.48.0/24 198.18.0.0/15 198.51.100.0/24 203.0.113.0/24 \
  224.0.0.0/4 240.0.0.0/4; do
  iptables -A "$CHAIN4" -d "$cidr" -j DROP
done
for resolver in "${DNS_RESOLVERS[@]}"; do
  iptables -A "$CHAIN4" -d "$resolver" -p udp --dport 53 -j ACCEPT
  iptables -A "$CHAIN4" -d "$resolver" -p tcp --dport 53 -j ACCEPT
done
iptables -A "$CHAIN4" -p tcp --dport 443 -j ACCEPT
iptables -A "$CHAIN4" -j DROP
if [[ "$HAD4" == "absent" ]]; then
  iptables -I OUTPUT 2 -m owner --uid-owner "$SERVICE_UID" -j "$CHAIN4"
fi
iptables -D OUTPUT -m owner --uid-owner "$SERVICE_UID" -j DROP

ip6tables -N "$CHAIN6" 2>/dev/null || true
ip6tables -F "$CHAIN6"
for cidr in \
  ::/128 ::1/128 ::ffff:0:0/96 64:ff9b::/96 64:ff9b:1::/48 \
  100::/64 2001::/23 2001:db8::/32 2002::/16 2620:4f:8000::/48 3fff::/20 5f00::/16 \
  fc00::/7 fe80::/10 ff00::/8; do
  ip6tables -A "$CHAIN6" -d "$cidr" -j DROP
done
ip6tables -A "$CHAIN6" -d 2000::/3 -p tcp --dport 443 -j ACCEPT
ip6tables -A "$CHAIN6" -j DROP
if [[ "$HAD6" == "absent" ]]; then
  ip6tables -I OUTPUT 2 -m owner --uid-owner "$SERVICE_UID" -j "$CHAIN6"
fi
ip6tables -D OUTPUT -m owner --uid-owner "$SERVICE_UID" -j DROP

echo "JARVIS official-page egress firewall installed for UID $SERVICE_UID."
