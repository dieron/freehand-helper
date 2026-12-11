# The "hypervisor host": a throwaway container that runs one QEMU/KVM virtual machine and drives it over SSH.
# Nothing on the WSL side needs sudo or apt: Docker passes /dev/kvm in, QEMU runs here as your own uid.
FROM debian:bookworm-slim

RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      qemu-system-x86 qemu-utils cloud-image-utils openssh-client python3 \
      iptables ca-certificates curl util-linux procps \
 && rm -rf /var/lib/apt/lists/*

# The orchestrator runs as the same uid/gid as the WSL user, so files written into shared folders belong to them,
# and in the kvm group (by the host's gid) so it can open /dev/kvm. ssh refuses to run for a uid with no passwd entry.
ARG UID=1000
ARG GID=1000
ARG KVM_GID=993
RUN (getent group "$GID" >/dev/null || groupadd -g "$GID" fh) \
 && (getent group "$KVM_GID" >/dev/null || groupadd -g "$KVM_GID" hostkvm) \
 && useradd -u "$UID" -g "$GID" -G "$(getent group "$KVM_GID" | cut -d: -f1)" -m -d /home/fh -s /bin/bash fh

# The scripts are mounted from the checkout at /hv on every run, so editing them needs no rebuild.
ENTRYPOINT ["/hv/entry.sh"]
