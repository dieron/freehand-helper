# Security model

Freehand's model runs any shell command it decides on, with no approval step. fhvm assumes the agent, or content it
reads (a hostile repository, a prompt injection in a document), may try to do harm. It limits what that harm can
reach to the sandbox and what you explicitly share.

The two backends give different boundaries:

| Backend | Where the agent runs | Boundary to your machine |
|---|---|---|
| `kvm` (Linux/WSL2 with KVM) | A fresh QEMU/KVM VM per task | A hardware-virtualized guest kernel, then an unprivileged QEMU in a container |
| `container` on macOS | A fresh container per task, in Docker Desktop's VM | The container, then Docker Desktop's VM (shared by all your containers) |
| `container` on Linux | A fresh container per task | Container isolation only: namespaces, cgroups, capabilities. It shares your kernel. |

The tables below describe the `kvm` backend unless they say otherwise. The container backend has its own section.

## What is protected

| Asset | Protection |
|---|---|
| Your files | The VM sees only the `--ro`/`--rw` folders and `/out`. Read-only shares are enforced twice: QEMU exports them with `readonly=on`, and Docker mounts them `:ro`. Root in the guest cannot write to them. fhvm refuses to share `/`, your home, `~/.ssh`, `~/.freehand`, `~/.fhvm`, `/etc`, `/root`, drive roots (`/mnt/c`) and Windows profile roots (`/mnt/c/Users/<name>`). |
| Your LAN and local services | The VM's traffic leaves through QEMU's user-mode NAT, as sockets of the container. Before dropping privileges, `entry.sh` installs an iptables `OUTPUT` filter in the container's network namespace that rejects 10/8, 172.16/12, 192.168/16, 169.254/16 (cloud metadata), 100.64/10, 127/8 and multicast. It also rejects IPv6 ULA and link-local. DNS is allowed only to the container's resolvers. The VM reaches the public internet, but not your router, NAS, other machines, the WSL host or Docker-published ports. |
| Your other credentials | The VM gets one API key: the chosen provider's (plus any `--key-env`). Nothing else from `~/.freehand` (other keys, hooks, settings), no SSH keys, no git credentials, no environment variables. |
| The host from the hypervisor | QEMU and the orchestrator run as your uid, not root, with every capability set empty (`CapEff`, `CapBnd`, `CapAmb` = 0) and `NoNewPrivs`. An escape from the guest into QEMU lands as an unprivileged process in a container. It still cannot change the firewall, because that needs `CAP_NET_ADMIN`, which was dropped. |
| Leftovers | Each task runs on a fresh copy-on-write overlay of the base image. The overlay is deleted when the VM powers off, and the container is removed. Nothing a task installs or changes persists to the next one. |

Checked on the development machine:

- writing to a read-only share fails with "Read-only file system";
- `curl` to `172.17.0.1` and `192.168.1.1` from the guest times out;
- a TCP connect to a Docker-published port on the WSL host is BLOCKED by default and OPEN with `--lan`;
- the orchestrator process shows zero capabilities and `NoNewPrivs: 1`;
- `secrets.env` is gone from the run directory once the VM has it.

## The container backend

The same controls apply, adapted:

- **Shares:** read-only bind mounts (`:ro`). Root in the container cannot remount them, because it has no
  `CAP_SYS_ADMIN`.
- **Firewall:** the same iptables rules, in the container's own network namespace. The agent keeps passwordless
  sudo (it needs it for apt). Root in the container still cannot change the rules: `entry.sh` drops `NET_ADMIN`
  and `NET_RAW` from the bounding set before vmctl starts, and every agent process descends from vmctl.
  Verified: PID 1's `CapBnd` has neither bit, and `sudo iptables -F` in the sandbox fails with "Permission denied
  (you must be root)".
- **The run directory** is mounted into the container (`/vm`), so the agent can read and change its own run's
  files there: status, events, summary. That gives it nothing beyond what it already controls, which is its own
  output. The API key is deleted from there before the agent starts.
- **Root in the container** has Docker's default capabilities minus the network ones, and no Docker socket. On
  Linux a kernel exploit would reach the host. On macOS it would reach Docker Desktop's VM, not macOS.

A bug found and fixed while testing this backend: follow-up turns were first started with `docker exec`. Processes
started that way receive the container's full capability set, `NET_ADMIN` included, not PID 1's reduced bounding
set. So a follow-up turn could have run `sudo iptables -F` and opened the LAN. Follow-ups now go through PID 1, and
`fhvm shell` drops the capabilities explicitly. Re-verified on both backends: the firewall still blocks a
Docker-published port on the host after an attempted flush, and `--lan` opens it.

## What is not protected

- **The API key.** The agent needs it to call the model, so it is in the VM (`~/.fhjob/secrets.env`). Anything
  running there can read it and send it out. Use a key with a spending limit, or a separate key for fhvm.
  With the `copilot` provider this is a GitHub token: use a fine-grained one with only the Copilot Requests
  permission, so it cannot touch your repositories, only spend your Copilot credits.
- **Exfiltration of shared data.** The VM has internet access, which it needs for the model API. Anything you share,
  read-only included, can be sent anywhere on the internet. Do not share secrets or confidential data you would not
  give the model provider and the code the agent runs.
- **Read-write shares and `/out`.** These are your real files. Whatever comes back may be hostile: scripts, a
  modified `.git/hooks` or `.git/config`, a `Makefile`, a `package.json` with an install script. Review it before
  running it outside the VM. Prefer read-only shares plus a patch in `/out`.
- **Cost.** Freehand's `max_cost_usd` cannot be set from outside in headless mode. `--timeout` (default one hour) is
  the only guard. The cost is reported after each turn.
- **Denial of service on the host.** The sandbox is bounded by `--cpus` and `--mem`. Disk use is bounded only by
  the 40 GB virtual disk (`kvm`) or by Docker's storage (`container`), and the agent can use the network freely.
- **Docker itself.** Being in the `docker` group is root-equivalent on the WSL side. fhvm uses Docker carefully,
  without privileged mode or the Docker socket, and only `/dev/kvm` as a device. But if `fhvm` itself or its
  checkout is compromised, so is the host. Keep the checkout writable only by you.
- **Prompt injection within the task.** The agent may be talked into doing something other than your task with the
  data you shared. The VM limits where that can go, not whether it happens.

## Choices worth knowing (kvm backend)

- The agent has passwordless sudo in the VM. The VM is the sandbox, and package installs are a large part of what
  the agent is for.
- Guest root can remount a read-only share as read-write in the guest. Writes still fail, because QEMU and Docker
  refuse them.
- `security_model=none` for 9p means files are created with QEMU's uid (yours) and guest chown/chmod are not stored.
  That keeps everything the agent writes owned by you, and nothing it writes can be setuid on the host.
- The guest's SSH host keys are the same in every clone, and fhvm skips host key checking. The connection is
  container-local (127.0.0.1:2222 inside the container's namespace), so nothing else can sit in the middle.

## Remote hosts

With `--host`, the sandbox boundary is the same, only on another machine. Two things change:

- Copies of the shared folders, including read-only ones, sit in `~/.fhvm/stage/<id>` on the host until
  `fhvm rm <id>`. Anyone with access to that account on the host can read them.
- The API key goes to the host for the run: piped over SSH into a mode-600 file, which fhvm on the host reads and
  deletes before the sandbox starts. Treat the host as able to see the key, like the sandbox itself.

The egress firewall blocks private and LAN addresses as seen from the host, so the sandbox cannot reach this
machine either.

## Hardening ideas, not implemented

- An allowlist egress proxy, so the VM reaches only the model API and package mirrors.
- A short-lived or scoped API key per run, from a gateway, instead of the long-lived one.
- A disk quota on the overlay, and a cap on the VM's network rate.
