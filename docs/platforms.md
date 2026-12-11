# Platforms

fhvm picks its backend on startup:

- `kvm` on x86-64 Linux when `/dev/kvm` exists (this includes WSL2);
- `container` everywhere else: macOS, arm64 Linux, Linux without KVM.

`FHVM_BACKEND=kvm` or `FHVM_BACKEND=container` overrides the choice. `fhvm doctor` prints which backend it will
use. Each backend has its own image (`fhvm build` builds the one for the current backend), and both can be built
side by side.

## Windows (WSL2)

fhvm runs inside the WSL distribution. It needs Docker Engine there (or Docker Desktop with WSL integration). The
`kvm` backend needs `/dev/kvm`, which WSL2 provides when nested virtualization is on: the default on Windows 11, or
`nestedVirtualization=true` under `[wsl2]` in `%UserProfile%\.wslconfig`, followed by `wsl --shutdown`.

Calling from Windows:

```powershell
wsl.exe -d Ubuntu --exec /mnt/c/path/to/freehand-helper/fhvm <command> ...
```

Or link it onto the WSL `PATH` once (in WSL: `ln -s /mnt/c/path/to/freehand-helper/fhvm ~/.local/bin/fhvm`) and
call it without the path. This is what the Claude Code skill does:

```powershell
wsl.exe --exec bash -lc 'fhvm "$@"' fhvm <command> ...
```

- Use `--exec`. `wsl.exe -- ...` hands the arguments to a Linux shell, which eats the backslashes in `C:\...`
  paths.
- From Git Bash, also set `MSYS_NO_PATHCONV=1`, or Git Bash rewrites `/mnt/c/...`.
- Windows paths (`C:\...`, `C:/...`, `\\server\share`) are converted with `wslpath`.
- State lives in the distribution (`~/.fhvm`). From Explorer it is `\\wsl$\Ubuntu\home\<you>\.fhvm`.
- The API key is read from the WSL side: its environment, or `~/.freehand/auth.json` written by `freehand login`
  in WSL.

Tested here: Windows 11, WSL2 kernel 5.15, Ubuntu 24.04, Docker 29. A VM boots in 10-15 s, and the base image
builds in about 3 minutes including the download.

## Linux

The same as WSL2 without the Windows layer. You need Docker Engine (rootful; your user in the `docker` group) and,
for the `kvm` backend, an x86-64 machine with `/dev/kvm`. You don't need to be in the `kvm` group yourself: the
container gets the device and runs QEMU in the device's group.

Docker Desktop for Linux runs containers inside its own VM without `/dev/kvm`. On it, use
`FHVM_BACKEND=container`.

Without KVM (some cloud VMs, arm64 boards), fhvm uses the `container` backend. The agent then runs as root-capable
(sudo) in a container that shares your kernel. That is the usual container boundary, weaker than a VM, and worth
knowing for really hostile code.

## macOS

macOS has no KVM, and Docker Desktop does not pass a virtualization device to containers, so fhvm uses the
`container` backend. Every container on a Mac runs inside the Linux VM of Docker Desktop (or OrbStack or Colima),
so the agent is two boundaries away from macOS: the container, then the VM. Unlike the `kvm` backend, that VM is
shared by all your containers rather than fresh per task. The container itself is fresh per task.

Setup:

```bash
brew install --cask docker          # or OrbStack / Colima; start it once
git clone https://github.com/dieron/freehand-helper.git ~/src/freehand-helper
ln -s ~/src/freehand-helper/fhvm ~/.local/bin/fhvm
export ANTHROPIC_API_KEY=...        # or: freehand login anthropic
fhvm doctor
fhvm build                          # builds the arm64 (or x86-64) agent image
```

Notes:

- macOS ships Python 3.9 with the command line tools, which is enough.
- Shared folders and `--out` must be inside Docker's file-sharing paths (Docker Desktop: Settings → Resources →
  File sharing; default `/Users`, `/Volumes`, `/private`, `/tmp`, `/var/folders`). A folder outside them is
  mounted empty.
- File ownership: Docker Desktop maps files the agent writes to your user, whatever uid it used inside.
- `--mem` cannot exceed the memory you gave Docker Desktop's VM.
- The image is built for the Mac's own architecture (arm64 on Apple Silicon). Freehand is pure Python, and most
  apt packages exist for arm64.
- Not yet tested on a real Mac. The container backend itself was tested end to end on Linux (WSL2).

## Remote hosts

The sandbox can run on another Linux machine, for example a spare PC or a home server, while you call fhvm here as
usual. Give the host with `--host` on any command, or set `FHVM_HOST`:

```bash
fhvm --host devbox doctor
fhvm --host devbox build
fhvm --host devbox run --ro ~/code/proj --rw ~/code/scratch --out ~/results "..."
fhvm wait <id>              # commands on that run go to its host by themselves
```

`HOST` is anything `ssh` accepts: an alias from `~/.ssh/config` or `user@address`. On Windows, fhvm runs in WSL,
whose ssh has its own config and keys. To use the Windows ones (your existing aliases and authorized key) instead,
set `FHVM_SSH` to Windows' ssh client:

```bash
export FHVM_SSH=/mnt/c/Windows/System32/OpenSSH/ssh.exe     # in WSL, e.g. in ~/.profile
```

rsync then runs over it as well. OpenSSH for Windows cannot share one connection between calls, so each step opens
its own; a run makes about ten.

**What the host needs:** the same as a local Linux machine (Docker with your user in the `docker` group; `/dev/kvm`
for the `kvm` backend, otherwise it uses `container`), plus `python3` and `rsync`. fhvm copies itself to
`~/.fhvm/src` on the host on every call, so the host never needs a checkout or updates. The host picks its own
backend, and `FHVM_BACKEND` set here is passed on.

**What this machine needs:** `ssh` and `rsync`, and SSH key login to the host (fhvm uses `BatchMode`, so it never
prompts for a password).

**How files move:**

- `run` copies every `--ro`/`--rw` folder to `~/.fhvm/stage/<id>/s<n>` on the host, and the sandbox shares those
  copies the usual way. The folders' guest paths are the same as for a local run.
- When a turn ends (`run`, `wait` or `send` returning, or `result` on a finished run), fhvm copies `/out` to `--out`
  here (default `~/.fhvm/remote/<id>/out`), and each `--rw` folder back over the local one, deletions included.
- If a `--rw` folder changed **here** while the agent worked, it is not overwritten: fhvm says so and leaves the
  agent's version on the host. `fhvm pull <id> --force` takes the agent's version; otherwise copy what you need from
  the host path it prints.
- Before a follow-up (`send`), local edits to the shared folders are sent up first.
- `fhvm pull <id>` copies everything back again at any time once the turn is over.
- `fhvm rm <id>` deletes the run and its copies on the host, and the record here.

**API key:** taken from this machine (environment or `freehand login` here), written to a mode-600 file in the
run's stage folder on the host, read and deleted by fhvm there as the run starts. If this machine has no key, the
host's own is used.

Runs live on the host: `fhvm --host devbox list` lists them there. `fhvm list` here adds one line for each run this
machine started elsewhere.

Ctrl-C while waiting only stops the waiting; the run goes on, and `fhvm wait <id>` resumes it and the copy-back.
