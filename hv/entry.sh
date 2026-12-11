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

if [ "$(id -u)" = 0 ]; then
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
