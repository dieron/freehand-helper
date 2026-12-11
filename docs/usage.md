# Using fhvm

`fhvm` runs where Docker runs: inside WSL2 on Windows, or directly on Linux and macOS. It picks a backend by itself:
`kvm` (a VM per task) on x86-64 Linux/WSL2 with `/dev/kvm`, `container` (a container per task) elsewhere.
`FHVM_BACKEND=kvm|container` forces one. See [platforms.md](platforms.md). Below, "sandbox" means either.

Paths given to `--ro`, `--rw`, `--out` and `-t` may be local paths or, on WSL, Windows paths (`C:\...`, `C:/...`).

## Calling it from Windows

```powershell
wsl.exe -d Ubuntu --exec /mnt/c/path/to/freehand-helper/fhvm <command> [options]
```

Use `--exec`. Plain `wsl.exe -- ...` hands the arguments to a Linux shell, which eats the backslashes in
`C:\...` paths. From Git Bash, also set `MSYS_NO_PATHCONV=1`, or Git Bash rewrites `/mnt/c/...` into a Windows
path. Progress and results go to stdout. Errors go to stderr.

## Commands

### `fhvm doctor`

Prints the backend and checks the Docker daemon, the images that backend needs (for `kvm`: `/dev/kvm`, the
hypervisor container image and the base VM image; for `container`: the agent image) and the API key for the default
provider. It exits 1 if anything is missing.

### `fhvm build`

Builds what the current backend needs:

- `kvm`: the hypervisor container image (if needed) and the base VM image `~/.fhvm/images/base.qcow2`. It downloads
  the Ubuntu 24.04 cloud image (about 600 MB, cached) and boots it once with cloud-init. That boot installs build
  tools, `uv` and Freehand, disables cloud-init and the apt timers, and powers the VM off. Takes about 3-10 minutes.
- `container`: the agent image `fhvm-agent:<hash>` from `hv/Dockerfile.agent` (Ubuntu 24.04, the same tools, `uv`,
  Freehand). Takes about a minute.

| Option | Meaning |
|---|---|
| `--rebuild` | Replace an existing image. For `kvm`, refused while runs still use the base image. |
| `--freehand-spec SPEC` | What `uv tool install` installs. Default `git+https://github.com/microsoft/FreeHand`. Pin it with e.g. `freehand-ai==0.1.5`. For [Copilot](#using-a-github-copilot-subscription), add the `copilot` extra. |
| `--packages "a b c"` | Extra apt packages to bake in, e.g. `"nodejs npm golang"`. |
| `--disk SIZE` | `kvm` only: virtual disk size, default `40G`. The disk is sparse, so only used space counts. |

### `fhvm run`

```
fhvm run [options] TASK...        # the task as words
fhvm run [options] -t FILE        # the task from a file
fhvm run [options] -              # the task from stdin
```

| Option | Default | Meaning |
|---|---|---|
| `--ro HOST[:GUEST]` | | Share a folder read-only. Repeatable. The guest path defaults to `/work/<folder name>`. |
| `--rw HOST[:GUEST]` | | Share a folder read-write. The agent edits your real files. Repeatable. |
| `--out DIR` | `~/.fhvm/runs/<id>/out` | Host folder that receives everything the agent writes to `/out`. |
| `--workdir PATH` | `/work` | Freehand's working directory in the guest. |
| `--in-share` | | Start in the first `--rw` folder instead. |
| `--provider P` | from `~/.freehand/config.json`, else `anthropic` | `anthropic`, `openai-responses`, `openai-chat`, `copilot` (see below). |
| `--model M` | Freehand's default for the provider | E.g. `claude-opus-5-5`. |
| `--effort E` | Freehand's default | `none`, `low`, `medium`, `high`, `xhigh`, `max`. |
| `--key-env NAME` | | Also pass this API key variable into the VM. Repeatable. |
| `--cpus N` | 4 | CPUs: of the VM, or the container's CPU limit. |
| `--mem MB` | 6144 | Memory: of the VM, or the container's memory limit. |
| `--timeout S` | 3600 | Wall-clock limit for the agent. Freehand is interrupted and partial results are kept. |
| `--keep` | | Keep the sandbox afterwards, for `send` and `shell`. |
| `--lan` | | Let the sandbox reach private/LAN addresses. |
| `-d`, `--detach` | | Print the run ID and return at once. |
| `--wait-timeout S` | | Stop waiting after S seconds (exit 3). The run continues. |
| `-q`, `--quiet` | | Do not stream progress while waiting. |

The API key comes from the environment variable (e.g. `ANTHROPIC_API_KEY`), or failing that from the keys that
`freehand login` saved in `~/.freehand/auth.json` on the machine running fhvm. ChatGPT sign-in is not supported,
only API keys.

### Using a GitHub Copilot subscription

Freehand's `copilot` provider (experimental in Freehand) uses GitHub's official Copilot SDK, so runs draw on your
Copilot plan's monthly AI Credits instead of a separate API bill. Use a personal plan (Free, Pro, Pro+, Max; Free
offers only the `auto` model). Freehand's docs say it refuses Business and Enterprise seats for now, because it does
not yet handle organization policies. Tested with Freehand 0.1.5 and Copilot SDK 2.0.6 on both backends.

1. **Build with the `copilot` extra.** This also pre-fetches the SDK's ~200 MB runtime into the image, so runs do
   not download it:
   ```bash
   fhvm build --rebuild --freehand-spec 'freehand-ai[copilot] @ git+https://github.com/microsoft/FreeHand'
   ```
   (`'freehand-ai[copilot]'` installs the PyPI release instead.)
2. **Create a token.** On GitHub: Settings, Developer settings, Personal access tokens, **Fine-grained tokens**.
   Resource owner: your personal account; repository access: public repositories (read-only); account permission
   **Copilot Requests**, nothing else; a short expiry. Classic `ghp_` tokens do not work. The browser sign-in of
   `freehand login copilot` does not help here: it stays on the host and never reaches the sandbox.
3. **Run with it** in `COPILOT_GITHUB_TOKEN`:
   ```bash
   export COPILOT_GITHUB_TOKEN=github_pat_...      # or keep it in a mode-600 file and `set -a; . file; set +a`
   fhvm run --provider copilot --model claude-sonnet-5.5 --ro ~/proj "..."
   ```
   `freehand models --provider copilot` (on the host, with the token exported) lists the models your plan offers.
   `fhvm run` refuses to start without the token, and `fhvm doctor` checks it when Copilot is your default
   provider.

Notes:

- **Cost.** Freehand has no Copilot prices, so `fhvm result` shows the run's tokens instead of a dollar figure, and
  `--json` gives `"cost_usd": null, "billed_by": "github-copilot"`. The real charge is on GitHub's billing page. An
  agent sends its whole transcript on every model call, so long runs on large models use credits quickly.
- **The token is in the sandbox** like any provider key (see [security.md](security.md)). A token limited to
  Copilot Requests cannot read your repositories, but anything in the sandbox could use it to spend your credits.
- `send` follow-ups stay on Copilot: the session keeps its provider.
- Every container-backend run shares the device ID the SDK wrote into the image at build time.

### Following a run

| Command | What |
|---|---|
| `fhvm wait ID [--timeout S] [-q]` | Stream progress until the current turn ends, then print the result. |
| `fhvm logs ID [-f] [--turn N]` | What the agent did so far: one line per command it ran, plus its messages. |
| `fhvm result ID [--turn N] [--json]` | Summary, status, time, cost (for Copilot: tokens), model, and the files in the output folder. |
| `fhvm status ID` | Raw `status.json`, with phase, boot time and the last turn's usage. |
| `fhvm list` | All runs: ID, phase, kept or not, first line of the task. |

A unique prefix of a run ID is enough.

### Kept sandboxes

| Command | What |
|---|---|
| `fhvm send ID [--model M] [--effort E] [--new] TASK` | Next message in the same Freehand session (`freehand -c`). With `--new`, a fresh session in the same sandbox instead: no earlier conversation, no boot, but the disk, `/out` and the shares carry over. Accepts `-t FILE`, `-d` and `-q` like `run`. |
| `fhvm shell ID [COMMAND...]` | A shell as `agent` inside: SSH into the VM, or a shell in the container with the same restricted capabilities as the agent. Without a terminal, a command is required. |
| `fhvm stop ID` | End it: the VM powers off, or the container exits. The disk overlay (VM) is deleted. |

`send` and `stop` leave a request file in the run directory (`turns/<n>/request`, `stop.request`), which the run's
own main process picks up. See [architecture.md](architecture.md) for why it isn't done with `docker exec`.

### Remote hosts

Every command takes `--host HOST` (or `FHVM_HOST=HOST` in the environment) to run the sandbox on another Linux
machine over SSH. Commands that take a run ID go to the run's host by themselves.

| Command | What |
|---|---|
| `fhvm pull ID [--force]` | Copy `/out` and the `--rw` folders back from the host. `--force` also while the turn is running, and overwrites `--rw` folders that changed here. |

See [platforms.md](platforms.md#remote-hosts) for what moves where.

### Cleaning up

`fhvm rm ID` deletes one finished run directory. `fhvm rm --finished` deletes all of them. Running VMs are
skipped.

## Exit codes

| Code | Meaning |
|---|---|
| 0 | The turn finished normally. |
| 1 | Failed, timed out, or lost (the container vanished). |
| 2 | Usage error, or something missing (base image, key, folder). |
| 3 | `wait`/`run --wait-timeout` gave up waiting; the run is still going. |

## Run phases

`starting` → `booting` → `preparing` → `running` → `done` (or `failed` / `timeout`), with `stopping` in between when
a VM powers off. The container backend passes through `booting` and `preparing` in about a second. With `--keep`, a finished turn leaves the run `idle` until `stop` makes it `stopped`. `lost` means
the container disappeared without recording an end, for example after Docker or WSL restarted.

## What a run leaves behind

`~/.fhvm/runs/<id>/`:

| File | What |
|---|---|
| `spec.json` | The run's settings: shares, model, limits, base image version. |
| `status.json` | Phase, boot time, last turn's status and usage. |
| `turns/<n>/task.md` | What you asked, without fhvm's header. |
| `turns/<n>/events.jsonl` | Freehand's `--json` event stream: tool calls, text, and the final `result` with usage. |
| `turns/<n>/activity.log` | Freehand's stderr. |
| `turns/<n>/summary.md`, `result.json`, `turn.json` | The final summary, the result event, and status/time/cost (plus `session_error` if `session/` could not be copied). |
| `session/` | Freehand's own session directory from the VM (`transcript.json`, `config.json`). |
| `serial.log`, `qemu.log` | `kvm` only: VM console and QEMU output, for boot problems. |
| `out/` | `/out`, unless `--out` pointed elsewhere. |

The VM disk overlay (`disk.qcow2`) is deleted when the VM powers off.

## Writing a good task

Freehand knows nothing except the task and fhvm's header. The header says it is in a disposable sandbox, lists the
shared folders and whether each is read-only, and says that results go to `/out` and that its final message is the
result. A good task adds:

- the goal and the context, with paths written as guest paths (`/work/<name>/...`);
- how to check the work is done: tests to run, expected output;
- exactly which files to produce in `/out`, with names and formats;
- what the final summary should say.

When the agent should change code but you want to review it first, share the code read-only and ask for a patch
in `/out`:

```bash
fhvm run --ro ~/proj --out ~/review "In /work/proj, make the failing tests pass. Work on a copy
(cp -r /work/proj ~/proj). Write the change as a unified diff to /out/fix.patch, and the pytest output to
/out/tests.txt."
```

## Environment variables

| Variable | Where | Meaning |
|---|---|---|
| `FHVM_BACKEND` | host | `kvm`, `container` or `auto` (default). Passed on to a remote host. |
| `FHVM_HOST` | client | Run on this host over SSH, like `--host`. `local` or empty: here. |
| `FHVM_SSH` | client | The ssh client for remote hosts, default `ssh`. On WSL, `/mnt/c/Windows/System32/OpenSSH/ssh.exe` uses Windows' ssh config and keys. |
| `FHVM_HOME` | host | State directory, default `~/.fhvm`. |
| `FREEHAND_HOME` | host | Where to read the default provider and saved keys, default `~/.freehand`. |
| `FHVM_WIN_HOME` | host | An extra path that `--ro`/`--rw` must refuse (e.g. a non-standard Windows profile). |
| `FHVM_KEEP_DISK=1` | passed to the container | `kvm`: keep `disk.qcow2` after the VM stops, for post-mortems. |
| `FHVM_CLOUD_URL` | passed to the container | `kvm`: another x86-64 cloud image for `build`. It must be Ubuntu or Debian with cloud-init. |
| `FHVM_BUILD_TIMEOUT` | passed to the container | `kvm`: seconds the provisioning boot may take, default 2400. |

## Troubleshooting

| Symptom | Look at |
|---|---|
| `doctor` picks `container` on a machine that should have KVM | `/dev/kvm` is missing. On WSL2, set `nestedVirtualization=true` under `[wsl2]` in `%UserProfile%\.wslconfig`, then `wsl --shutdown`. |
| A shared folder looks empty (macOS) | It is outside Docker Desktop's file-sharing paths. See [platforms.md](platforms.md#macos). |
| Run stays in `booting`, then `failed` | `serial.log` in the run directory (VM console) and `qemu.log`. |
| `GitHub Copilot sign-in was not accepted` | The sandbox signs in only with `COPILOT_GITHUB_TOKEN`: check that it is fine-grained, has Copilot Requests, and has not expired. Ignore the advice to run `freehand login copilot`. |
| `failed` with nothing in `events.jsonl` | `turns/1/activity.log`: Freehand's own error, often the API key or the model name. |
| `no-result` status | Freehand was killed before it printed its result (timeout or stop). The partial text is in `summary.md`. |
| Paths with backslashes not found | Call through `wsl.exe --exec` (see above). |
| Build fails | `~/.fhvm/images/build/serial.log` (cloud-init output). Rerun `fhvm build`. |
| Build or run hangs on `Temporary failure resolving` | The VM's DNS goes to the first resolver in the container's `/etc/resolv.conf`, which Docker copies from the host. `entry.sh` moves resolvers that answer to the front; if none answers, fix the host's DNS (`resolvectl status`) or Docker's (`"dns"` in `/etc/docker/daemon.json`). |
| Remote: `NOT copied back` | A `--rw` folder changed here during the run. The message says where the agent's version is; `fhvm pull ID --force` takes it. |
