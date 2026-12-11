# freehand-helper

Run the [Freehand](https://github.com/microsoft/FreeHand) coding agent in a throwaway sandbox, and drive it from
Claude Code.

Freehand is a minimal agent harness: one `bash` tool, no sandbox, no approval prompts. That makes it fast and cheap
with a frontier model, but it also means every command the model decides on runs with your permissions. `fhvm`
gives each task a fresh, disposable Ubuntu sandbox that sees only the folders you share. You get the agent's
summary and an output folder back, and then the sandbox is deleted.

```
fhvm run --ro ~/code/payments --out ~/reviews/payments \
  "Review /work/payments for injection bugs. Write /out/report.md: file:line, severity, exploit sketch, fix."
```

## Platforms

| Where | Backend | Boundary per task | Status |
|---|---|---|---|
| Windows (WSL2), x86-64 Linux with `/dev/kvm` | `kvm` | A fresh QEMU/KVM virtual machine. QEMU runs in a Docker container, so no sudo is needed. | Tested on WSL2 |
| macOS (Apple Silicon or Intel) | `container` | A fresh container inside Docker Desktop's (or OrbStack's or Colima's) Linux VM | Not tested on a Mac yet |
| Linux without KVM (or arm64) | `container` | A fresh container. It shares the host kernel, which is weaker than a VM. | Tested on WSL2 with `FHVM_BACKEND=container` |

The sandbox can also run on another Linux machine: `--host HOST` (or `FHVM_HOST`) sends the run there over SSH,
copies the shared folders over and copies `/out` and read-write folders back. See
[Remote hosts](docs/platforms.md#remote-hosts).

The backend is picked automatically. `FHVM_BACKEND=kvm|container` forces one. Both behave the same: the same
commands, read-only and read-write shares, `/out`, an egress firewall that blocks private and LAN addresses, kept
sessions with follow-ups, and the same result format.

## Requirements

- Docker: Docker Engine on Linux and in WSL2, Docker Desktop, OrbStack or Colima on macOS. Your user must be able to
  run `docker`.
- Python 3.9+ on the machine that runs `fhvm`. It uses only the standard library.
- An API key for the model provider: `ANTHROPIC_API_KEY` or `OPENAI_API_KEY` in the environment, or saved with
  `freehand login anthropic` / `freehand login openai` on that machine.
  Or a GitHub Copilot personal plan: see [Using a GitHub Copilot subscription](docs/usage.md#using-a-github-copilot-subscription).
- For the `kvm` backend: `/dev/kvm`. On WSL2, nested virtualization must be on (it is by default on Windows 11).

## Quick start

```bash
git clone https://github.com/dieron/freehand-helper.git && cd freehand-helper
ln -s "$PWD/fhvm" ~/.local/bin/fhvm     # optional
fhvm doctor                             # backend, Docker, image, API key
fhvm build                              # once: ~1 min (container) or ~3-10 min (VM base image)
fhvm run --ro ./some/project "Summarise what /work/project does in /out/summary.md"
```

From Windows, call it through WSL with `--exec`, which keeps backslashes in paths intact:

```powershell
wsl.exe -d Ubuntu --exec /mnt/c/path/to/freehand-helper/fhvm run --ro "C:\code\proj" --out "C:\results" "..."
```

## Everyday use

```bash
fhvm run -d --ro ~/data -t task.md              # detach; prints the run ID
fhvm wait <id> --timeout 540                    # exit 0 done, 1 failed, 3 still running
fhvm logs <id>                                  # what the agent did so far
fhvm result <id> [--json]                       # summary, files in /out, time, cost

fhvm run --keep --ro ~/proj "Explain the architecture in /out/arch.md"
fhvm send <id> "Now add a sequence diagram for the login flow"
fhvm shell <id>                                 # look around inside
fhvm stop <id>
```

Each task automatically gets a short header that tells Freehand it is in a disposable sandbox, lists the shared
folders and whether each is read-only, and says that results go to `/out` and its last message is the result.

## Claude Code skill

`skill/freehand-vm` is a Claude Code skill that delegates a task to Freehand and checks the result. It is
**user-invoked only**: Claude never starts it on its own, you type `/freehand-vm`. Even then it shows the plan
(shares, output folder, model, timeout, task) and waits for your yes before each run. Install it:

```bash
cp -r skill/freehand-vm ~/.claude/skills/                                   # macOS, Linux
```
```powershell
Copy-Item -Recurse -Force .\skill\freehand-vm $env:USERPROFILE\.claude\skills\   # Windows
```

## Documentation

- [docs/usage.md](docs/usage.md): every command and option, exit codes, run files, writing good tasks,
  environment variables, troubleshooting
- [docs/platforms.md](docs/platforms.md): Windows/WSL2, Linux and macOS specifics
- [docs/architecture.md](docs/architecture.md): how the two backends are built and what a run does
- [docs/security.md](docs/security.md): what is protected, what is not, and what was verified
- [docs/skill.md](docs/skill.md): the Claude Code skill and its consent rules

## Layout

| Path | What |
|---|---|
| `fhvm` | Host CLI (Python, stdlib only) |
| `hv/Dockerfile` | `kvm` backend: the hypervisor container (QEMU, cloud-image-utils, ssh, iptables) |
| `hv/Dockerfile.agent` | `container` backend: the sandbox image (Ubuntu 24.04, build tools, uv, Freehand) |
| `hv/entry.sh` | Container entry: egress firewall as root, then drop privileges |
| `hv/vmctl.py` | In-container orchestrator: base image build, boot, mounts, run Freehand, collect, follow-ups |
| `skill/freehand-vm/SKILL.md` | The Claude Code skill |
| `docs/` | Documentation |

## Status

Personal tooling, alpha. Tested end to end on Windows 11 + WSL2 (Ubuntu 24.04, Docker 29) with both backends, with
Freehand 0.1.5 and Claude Opus 5.5. The macOS path is written to work with Docker Desktop but has not been run on a
Mac yet.

## License and affiliation

MIT, see [LICENSE](LICENSE).

This is an independent project. It is not affiliated with, endorsed by or supported by Microsoft, Anthropic or
OpenAI. [Freehand](https://github.com/microsoft/FreeHand) is a Microsoft project under its own MIT license. fhvm
does not include its code: it installs Freehand from its repository into the sandbox image at build time. Claude,
Claude Code and other names are trademarks of their owners and are used here only to describe compatibility.
