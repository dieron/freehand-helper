#!/bin/bash
# Container entry point. Starts as root only to install the egress firewall, then drops to the host user's uid
# without the capability to change it, so nothing that runs afterwards (orchestrator, QEMU, the agent) can undo it.
#
# KVM backend: the VM reaches the network through QEMU's user-mode NAT, i.e. as ordinary sockets of this container.
# Container backend: the agent's own sockets are this container's. Either way, blocking
# private address ranges here keeps the VM off your LAN, the WSL host's services (databases, Docker-published ports)
# and cloud metadata addresses, while public internet (the model API, package mirrors) still works.
# FHVM_LAN=1 turns this off.
set -euo pipefail

firewall() {
    local ipt=iptables
    if ! $ipt -L OUTPUT -n >/dev/null 2>&1; then
        ipt=iptables-legacy
        $ipt -L OUTPUT -n >/dev/null 2>&1 || { echo "fhvm: cannot program iptables (missing NET_ADMIN?)" >&2; return 1; }
    fi
    $ipt -A OUTPUT -o lo -j ACCEPT
    $ipt -A OUTPUT -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT
    # DNS to the resolvers Docker gave this container, which on WSL are private addresses themselves
    for ns in $(awk '/^nameserver/ {print $2}' /etc/resolv.conf); do
        case "$ns" in *:*) continue ;; esac
        $ipt -A OUTPUT -d "$ns" -p udp --dport 53 -j ACCEPT
        $ipt -A OUTPUT -d "$ns" -p tcp --dport 53 -j ACCEPT
    done
    for net in 10.0.0.0/8 172.16.0.0/12 192.168.0.0/16 169.254.0.0/16 100.64.0.0/10 127.0.0.0/8 224.0.0.0/4; do
        $ipt -A OUTPUT -d "$net" -j REJECT
    done
    if command -v ip6tables >/dev/null 2>&1; then
        ip6tables -A OUTPUT -o lo -j ACCEPT 2>/dev/null || true
        ip6tables -A OUTPUT -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT 2>/dev/null || true
        ip6tables -A OUTPUT -d fc00::/7 -j REJECT 2>/dev/null || true
        ip6tables -A OUTPUT -d fe80::/10 -j REJECT 2>/dev/null || true
    fi
}

# Put the resolvers that answer first. Docker copies the host's list, which may start with a dead one (a Pi-hole that
# is down, say); glibc moves on after a timeout, but QEMU's user-mode NAT forwards the VM's DNS to the first one only.
order_resolvers() {
    python3 - <<'PY' || true
import random, socket, struct
lines = open("/etc/resolv.conf").read().splitlines()
ns = [l.split()[1] for l in lines if l.startswith("nameserver") and len(l.split()) > 1]

def answers(ip):
    q = struct.pack(">HHHHHH", random.randint(0, 65535), 0x0100, 1, 0, 0, 0) + b"\x00" + struct.pack(">HH", 2, 1)
    try:
        s = socket.socket(socket.AF_INET6 if ":" in ip else socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(1.5)
        s.sendto(q, (ip, 53))
        return len(s.recv(512)) >= 12
    except OSError:
        return False

good = [n for n in ns if answers(n)]
if good and good != ns[:len(good)]:
    rest = [l for l in lines if not l.startswith("nameserver")]
    order = good + [n for n in ns if n not in good]
    open("/etc/resolv.conf", "w").write("\n".join([f"nameserver {n}" for n in order] + rest) + "\n")
PY
}

if [ "$(id -u)" = 0 ]; then
    order_resolvers
    if [ "${FHVM_LAN:-0}" != 1 ]; then
        firewall
    fi
    if [ "${FHVM_BACKEND:-kvm}" = container ]; then
        # Container backend: the agent itself lives here and keeps sudo (package installs), so root in this
        # container stays possible; only the network capabilities leave the bounding set, so even root cannot
        # undo the firewall.
        exec setpriv --reuid=agent --regid="$(id -g agent)" --init-groups \
            --bounding-set=-net_admin,-net_raw \
            env HOME=/home/agent USER=agent PATH=/home/agent/.local/bin:/usr/sbin:/usr/bin:/sbin:/bin \
            python3 /hv/vmctl.py "$@"
    fi
    # KVM backend: the VM is the sandbox; the orchestrator and QEMU keep no privilege at all.
    exec setpriv --reuid=fh --regid="$(id -g fh)" --init-groups --inh-caps=-all --bounding-set=-all \
        env HOME=/home/fh USER=fh PATH=/usr/sbin:/usr/bin:/sbin:/bin python3 /hv/vmctl.py "$@"
fi
exec python3 /hv/vmctl.py "$@"
