# Architecture

fhvm has two backends that share one CLI, one orchestrator (`hv/vmctl.py`), one entry script and one run format.
They differ only in where the agent's commands execute:

- `kvm`: in a QEMU/KVM guest. The Docker container is just the hypervisor host, reached over SSH.
- `container`: in the Docker container itself.

## The kvm backend

```
Windows ── wsl.exe --exec ──> WSL2 Ubuntu
                               └─ fhvm  (host CLI, stdlib Python)              ~/.fhvm/{images,runs,ssh}
                                   └─ docker run fhvm-hv:<hash>   --device /dev/kvm, NET_ADMIN (dropped),
                                       │                          no-new-privileges, --rm
                                       └─ entry.sh  (root: iptables egress filter → setpriv to your uid, no caps)
                                           └─ vmctl.py run
                                               ├─ qemu-img: disk.qcow2 overlay → /images/base.qcow2
                                               ├─ qemu-system-x86_64 (KVM)  ── Ubuntu 24.04 guest
                                               │     virtio-net (user NAT, ssh on 127.0.0.1:2222)
                                               │     9p: s0..sN = /shares/i (ro|rw), out = /out
                                               └─ ssh agent@guest
                                                     mount 9p shares, write ~/.fhjob/{turn-N.md,secrets.env}
                                                     freehand -p - --json  →  events.jsonl / activity.log
                                                     tar ~/.freehand/sessions  →  session/
```

### Why QEMU runs inside Docker

On the development machine, WSL2 exposes `/dev/kvm` (nested virtualization), but the user is not in the `kvm`
group, QEMU is not installed, and `sudo` needs a password. The user is in the `docker` group, and the Docker daemon
can pass `/dev/kvm` into a container. So the hypervisor ships as a small Debian image (`hv/Dockerfile`) holding
QEMU, `qemu-img`, `cloud-localds`, the OpenSSH client, Python and iptables. Nothing is installed on the WSL side.

The image is built with the WSL user's uid/gid and the host's `kvm` gid baked in. The orchestrator and QEMU then
run as that uid in a group that can open `/dev/kvm`. Files the agent writes through 9p end up owned by the user, and
ssh works (it refuses to run for a uid with no passwd entry). The image tag is a hash of the Dockerfile and those
ids, so changing either rebuilds it automatically.

The scripts (`entry.sh`, `vmctl.py`) are mounted read-only from the checkout at `/hv` on every run rather than
baked in, so editing them needs no image rebuild.

The container is also what keeps a detached run alive. The whole run (boot, task, collect, power off) happens in
the container, which `dockerd` manages. No host process has to survive the `wsl.exe` call that started it.

### The base image

`fhvm build` runs `vmctl.py build` in the container:

1. Download the Ubuntu 24.04 cloud image (cached in `~/.fhvm/images`).
2. Convert it to qcow2 and resize it to 40 GB (sparse).
3. Make a cloud-init seed (`cloud-localds`) that:
   - creates user `agent` (uid 1000, passwordless sudo, fhvm's SSH public key, password login off);
   - installs `git curl build-essential python3 python3-venv python3-pip jq unzip zip ripgrep tree file less nano
     rsync` plus any `--packages`;
   - installs `uv`, then Freehand with `uv tool install --python 3.12 <spec>`;
   - disables the apt timers, unattended-upgrades and snapd (faster boots, no dpkg lock fights);
   - writes `FHVM_BUILD_OK` and the Freehand version to the serial console;
   - disables cloud-init for future boots and powers off.
4. Boot it once (no network forwarding) and watch the serial log for the markers.
5. On success, move it to `base.qcow2` and record `base.json` (build time, Freehand version, spec).

The NIC gets a fixed MAC address in every boot. The netplan config that cloud-init wrote at build time matches it
by MAC, so it keeps working in every clone even with cloud-init disabled.

## The container backend

```
macOS / Linux ──> fhvm (host CLI)
                   └─ docker run fhvm-agent:<hash>   NET_ADMIN (dropped by PID 1), --cpus/--memory, --rm
                       └─ entry.sh (root: iptables egress filter → setpriv to `agent`, no NET_ADMIN/NET_RAW in the
                           │        bounding set)
                           └─ vmctl.py run  (PID 1, as agent)
                                 bind mounts: shares at /work/<name> (ro|rw), /out, the run dir at /vm
                                 freehand -p - --json  →  events.jsonl / activity.log
```

`hv/Dockerfile.agent` is the sandbox: Ubuntu 24.04 with the same packages as the VM base image, `sudo`, `uv` and
Freehand, and a user `agent` with the host's uid/gid. It plays the part of the base VM image, and `fhvm build`
builds it for the current backend. The container plays the part of the VM. vmctl's "run a command as the agent"
becomes a local `bash -c` instead of SSH, the shares are bind mounts at their guest paths instead of 9p, and there
is no boot.

The agent keeps `sudo`, so the container is started without `no-new-privileges`, and root in it keeps Docker's
default capabilities except the two network ones. `entry.sh` removes `NET_ADMIN` and `NET_RAW` from the bounding
set before starting vmctl, so no process descending from it can get them back, sudo included. That is why the
firewall holds even against root in the container.

On macOS this container runs inside Docker Desktop's Linux VM. On Linux it shares the host kernel.

## A run

`fhvm run` (host):

1. Parses the shares and refuses dangerous ones (`/`, home, `~/.ssh`, state directories, drive roots, the Windows
   profile root). Converts Windows paths with `wslpath`.
2. Creates `~/.fhvm/runs/<id>/` with `spec.json`, `turns/1/task.md`, and `secrets.env` (mode 600, only the chosen
   provider's key plus any `--key-env`).
3. Starts the container detached, named `fhvm-<id>`. Mounts: the run directory (`/vm`), the output folder (`/out`)
   and `hv/` (ro). For `kvm` also the images (ro), the SSH keys (ro) and each share at `/shares/<i>` (`:ro` for
   read-only). For `container`, each share at its guest path (`:ro` for read-only).
4. Unless `--detach`, polls `status.json` and tails `events.jsonl` until the turn ends.

`vmctl.py run` (container; the `container` backend skips the boot and the 9p mounts):

1. `booting`: creates the overlay `disk.qcow2` on the base and starts QEMU. Each share becomes a `-virtfs` with
   `security_model=none`, with `readonly=on` for read-only shares.
2. Waits for SSH (typically 10-15 s).
3. `preparing`: mounts the 9p shares in the guest (`trans=virtio,version=9p2000.L,cache=none`, `ro` where needed),
   copies the secrets into the VM, and deletes `/vm/secrets.env`.
4. `running`: writes `~/.fhjob/turn-1.md`, which is fhvm's header (environment, folders, where results go, "your
   last message is the result") followed by the task. Runs `freehand -p - --json [--provider --model --effort]` in
   the working directory, with stdout to `turns/1/events.jsonl` and stderr to `activity.log`. Enforces `--timeout`
   with `pkill -INT`, then `-KILL`.
5. Collects: takes the last `result` event and writes `result.json` and `summary.md` (or, with no result, the
   streamed text). Tars `~/.freehand/sessions` out of the guest and extracts it with `tarfile`'s `data` filter,
   since guest content is untrusted. The hypervisor image's Python (bookworm, 3.11.2) predates that filter, so there
   vmctl extracts by hand: regular files and directories only, relative paths inside `session/`, nothing else. If
   the copy fails, the reason goes to `activity.log` and to `session_error` in `turn.json`. Writes `turn.json`.
6. Without `--keep`: `systemctl poweroff`, waits for QEMU, deletes the disk overlay, sets the final phase, and the
   container exits (`--rm`). With `--keep`: phase `idle`, and the process waits on QEMU.

### Kept runs, follow-ups and stop

With `--keep`, the main vmctl process stays up after turn 1 and watches the run directory:

- `fhvm send` writes `turns/N/task.md` and `opts.json` (per-turn `--model`/`--effort`, and `new` for `--new`),
  then an empty `turns/N/request`. vmctl runs turn N with `freehand -c` (the most recent session in the working
  directory). With `new` it runs plain `freehand` with the run's provider and fhvm's header again, which starts a
  fresh session; later turns without `--new` continue that one.
- `fhvm stop` writes `stop.request`. vmctl powers the VM off (or just exits), deletes the disk overlay, records
  `stopped`, and the container ends. If that takes over 90 s, `docker rm -f` follows.

The obvious alternative, `docker exec ... vmctl send`, is deliberately not used. A process started by `docker exec`
gets the container's full capability set, including the `NET_ADMIN` that entry.sh needs for the firewall. It does
not inherit the reduced bounding set of PID 1. In the container backend, a follow-up turn started that way let
`sudo iptables -F` remove the firewall. This was found in testing and fixed by routing every agent process through
PID 1. `fhvm shell` still uses `docker exec`, but it starts as root and immediately `setpriv`s to `agent` with
the network capabilities dropped. In the kvm backend, exec'd processes only run SSH as the unprivileged
orchestrator user.

## Files

| File | Role |
|---|---|
| `fhvm` | Host CLI: backend choice, argument parsing, path conversion, share policy, API key lookup, Docker invocation, progress and result rendering. |
| `hv/Dockerfile` | `kvm`: the hypervisor image. |
| `hv/Dockerfile.agent` | `container`: the sandbox image. |
| `hv/entry.sh` | Container entry: egress firewall as root, then `setpriv` to the orchestrator (`kvm`: every capability set cleared) or the agent (`container`: no network capabilities). |
| `hv/vmctl.py` | In-container orchestrator: `build` (VM base image), `run` (including kept-run follow-ups). |
| `skill/freehand-vm/SKILL.md` | Claude Code skill (user-invoked) that drives `fhvm`. |
