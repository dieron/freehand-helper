---
name: freehand-vm
description: Delegate a task to the Freehand coding agent (microsoft/FreeHand) running in a disposable sandbox (a KVM virtual machine on Linux/WSL, a container inside Docker Desktop's VM on macOS), with access only to the folders the user chooses, and collect its result; also check on, follow up with, or stop a run. Works from Windows, macOS and Linux. Invoked only by the user with /freehand-vm.
disable-model-invocation: true
---

# Freehand in a sandbox (fhvm)

## Consent first

This skill runs only when the user types `/freehand-vm`. Never start it, or call `fhvm`, on your own initiative,
even when a task looks like a good fit. Suggesting it in a sentence is fine; running it is not.

Even after the user invokes it, **confirm before every `fhvm run`** (and before any `fhvm build`) unless their
message already gave every item. Show the plan in a few lines and wait for an explicit yes:

- the folders to share, each marked read-only or **read-write (edits their real files)**;
- where `/out` lands (`--out`);
- the model, effort and `--timeout` (the timeout is the only cost guard);
- `--lan` if you want it (off by default);
- which sandbox it will be (`fhvm doctor` shows the backend: a VM per task, or a container), and on which host;
- the task text you will send to Freehand, or a summary of it if it is long.

Checking on a run the user started (`wait`, `logs`, `result`, `list`, `status`) needs no confirmation. Follow-ups
(`send`) and `stop` do, unless the user asked for that exact step. Never share more than the plan they approved.

## What it is good for

Freehand runs fully autonomously in the sandbox (sudo, installs anything, no approval prompts), so it suits work
you would not let an unsupervised agent do on the real machine:

- **Untrusted code:** clone and run an unknown repo, its install scripts or tests, or a package you are evaluating,
  and report what it does. Inspect suspicious files shared read-only.
- **Messy unattended work:** get a project building from scratch, fight toolchains and dependency conflicts, try
  upgrades or migrations on a read-only copy and return a patch.
- **Clean-room checks:** does the README's setup work on a fresh Ubuntu? Reproduce a CI failure without polluting
  the machine. Every run starts from the same clean image.
- **Experiments:** the same task in identical clean sandboxes, to compare harnesses or models. Each run keeps its
  cost, tokens and full transcript. For short tasks, one kept sandbox with a fresh session per model saves the boot
  each time (see [Several tasks in one sandbox](#several-tasks-in-one-sandbox)).
- **Delegation:** self-contained subtasks in parallel (one sandbox each), or an independent second-opinion review
  (read-only share, report in `/out`) from an agent that has not seen this conversation.

## What it is not good for (say so instead of running it)

- Anything that needs the user's credentials or access: `git push`, private APIs, local databases or services
  (reachable only with `--lan`), ChatGPT sign-in. Only one provider API key goes into the sandbox.
- Windows- or macOS-specific work: the sandbox is Ubuntu Linux.
- Interactive or GUI work: it runs headless.
- Tiny edits: startup takes a few seconds (container) to about 20 s (VM), plus Freehand's own context; doing it
  directly is quicker. A kept sandbox (`send --new`) removes the boot but not the rest.
- Weaker models: Freehand's advantage depends on a frontier model; with smaller ones a conventional harness does
  better.
- Confidential data the user would not want to leave the machine: the sandbox has internet access, and anything in
  it (including the API key) can be sent out. Share only what the task needs, read-only where possible.

## How it works

Freehand has no sandbox of its own: its single `bash` tool runs whatever the model decides. `fhvm` puts the
boundary around it, with one of two backends, picked automatically:

- **kvm** (x86-64 Linux, WSL2 with `/dev/kvm`): every task boots a fresh Ubuntu 24.04 VM (QEMU/KVM, run inside a
  Docker container) from a prepared base image. Shares enter over 9p.
- **container** (macOS, or Linux without KVM): every task gets a fresh Ubuntu 24.04 container. On macOS all
  containers run inside Docker Desktop's Linux VM, so the Mac itself stays outside. Shares are bind mounts.

Either way only the named folders are shared, private/LAN addresses are blocked, results come back through an
output folder and Freehand's final summary, and the sandbox is deleted afterwards.

## Calling it

`fhvm` is one Python file in the freehand-helper checkout; it needs Docker (and Python 3.9+) where it runs.

**Windows:** fhvm runs inside WSL, linked onto the WSL user's `PATH` (`ln -s /mnt/c/.../freehand-helper/fhvm
~/.local/bin/fhvm`). Call it through a login shell, passing the arguments with `--exec` so they reach fhvm
unchanged. Plain `wsl.exe -- ...` hands them to a Linux shell, which eats the backslashes in Windows paths:

- Bash tool (Git Bash): `MSYS_NO_PATHCONV=1 wsl.exe --exec bash -lc 'fhvm "$@"' fhvm <args>`
  (without `MSYS_NO_PATHCONV=1`, Git Bash rewrites arguments that look like Unix paths)
- PowerShell tool: `wsl.exe --exec bash -lc 'fhvm "$@"' fhvm <args>`

This uses the default WSL distribution; add `-d <name>` after `wsl.exe` for another. If `fhvm` is not found, ask
the user where their freehand-helper checkout is and use its `fhvm` by path, or offer to create the link.
Windows paths (`C:\...`, `C:/...`) are accepted for `--ro`, `--rw`, `--out` and `-t`.

**macOS and Linux:** run it directly. Use `fhvm` if `command -v fhvm` finds it, otherwise the checkout's `fhvm`
(e.g. `~/src/freehand-helper/fhvm`); if you cannot find a checkout, ask the user where it is (or to clone it and
link it: `ln -s "$PWD/fhvm" ~/.local/bin/fhvm`). Docker must be running: Docker Desktop, OrbStack or Colima on
macOS, Docker Engine on Linux. On macOS, folders you share or use as `--out` must be inside Docker's shared paths
(by default `/Users`, `/Volumes`, `/private`, `/tmp`).

**On another machine:** if the user wants the sandbox on a remote Linux box (or `FHVM_HOST` is set), add
`--host HOST` (an ssh alias usable from where fhvm runs; on Windows that is WSL, or Windows' own aliases with
`FHVM_SSH=/mnt/c/Windows/System32/OpenSSH/ssh.exe`, which you can set inside the `bash -lc` string). fhvm copies the shared folders
there and copies `/out` and `--rw` folders back when the turn ends. Commands on that run ID go to its host by
themselves. Mention the host in the confirmation, since copies of the shared folders and the API key go to it. If a
`--rw` folder changed locally during the run, fhvm does not overwrite it: tell the user, and use
`FHVM pull <id> --force` only if they say so.

Below, `FHVM` stands for the whole command prefix for the current platform. Progress and results go to stdout.

## Workflow

1. **Check the setup** with `FHVM doctor`. It shows the backend and what is missing. If the image is missing, run
   `FHVM build` (one time: about 1 minute for the container image, 3-10 minutes for the VM base image; run it in the
   background). `FHVM build --rebuild --packages "nodejs npm"` bakes in extra apt packages.
2. **Choose what to share. Share as little as possible.**
   - `--ro PATH[:GUEST]` gives read-only access (the default guest path is `/work/<folder name>`). Use it for code or
     data the agent only reads.
   - `--rw PATH[:GUEST]` lets the agent change the user's real files. Use it only when the user asked for changes in
     place. Otherwise share read-only and have the agent write its changes (a patch, new files) to `/out`.
   - `--out PATH`: the folder that receives everything the agent writes to `/out`. Point it at a folder the user
     can open (e.g. next to their project) when they want the files there. It defaults to `~/.fhvm/runs/<id>/out`.
   - fhvm refuses to share `/`, home directories, `~/.ssh`, the Freehand or fhvm state, drive roots or `/Volumes`.
3. **Write the task for Freehand.** It knows nothing about this conversation. fhvm already tells it that it is in a
   disposable sandbox, which folders exist where, and that results go in `/out`. Your task text should give:
   - the goal and the context it needs, with paths written as guest paths (`/work/<name>/...`);
   - how to check the work is done (tests to run, expected output);
   - exactly which files to produce in `/out` (names and format, e.g. `/out/report.md`, `/out/changes.patch`);
   - what the final summary should contain. That summary is returned as the result.
   For a long task, write it to a file and pass `-t FILE`.
4. **Start it detached and wait in slices.** Shell tool calls time out at 10 minutes:
   ```
   FHVM run --detach --ro /path/to/repo --out /path/to/results -t task.md
   FHVM wait <id> --timeout 540        # exit 0 done, 1 failed/timeout, 3 still running: call again
   ```
   Alternatively, run `FHVM run ...` (without `--detach`) in the background and wait for it to finish.
   `FHVM logs <id>` shows what the agent did so far; tell the user the highlights while it runs.
5. **Collect the result** with `FHVM result <id>` (or `--json`). It gives the summary, status, time, cost, and the
   files in the output folder. Read the output files you need, check them against the task, and report to the user
   what Freehand produced, where it is, and what it cost. Do not pass on its claims unchecked: verify the key ones
   (run the tests, open the files).

## Several tasks in one sandbox

Without `--keep`, every `run` boots a new sandbox: about 15 s of VM boot plus a few seconds of setup and copying
back, which is more than half the time of a short task. With `--keep` the sandbox stays up, and `send` gives it
the next task in one of two ways:

| Command | Freehand sees | Use it for |
|---|---|---|
| `FHVM send <id> "..."` | The whole earlier conversation (`freehand -c`). | Follow-ups: "now also fix the tests", "explain line 40". |
| `FHVM send <id> --new "..."` | Only fhvm's header and this task, as in a fresh `run`. | Independent tasks: the same task with another model, a batch of small unrelated jobs. |

```
FHVM run --keep --model claude-sonnet-5.5 --ro /path/to/in --out /path/to/results "task, write /out/results-sonnet.txt"
FHVM send <id> --new --model grok-4.7 "task, write /out/results-grok.txt"
FHVM send <id> --new --model kimi-k3  "task, write /out/results-kimi.txt"
FHVM stop <id>
```

What carries over, and what to do about it:

- **The sandbox's disk, `/out` and the shares stay the same.** A later session can see the files earlier ones wrote
  to `/out` or anywhere else, and whatever they installed. Give each task its own output file names, and do not
  use `--new` where the tasks must not see each other's work or where a clean machine matters (clean-room checks,
  untrusted code, a strict comparison): use separate `run`s for those and say why.
- **The provider is fixed** for the life of the sandbox. `--model` and `--effort` can change on every `send`; a
  different provider needs a new `run`.
- **Shares and `--out` are fixed** at `run` time. A task that needs another folder needs a new `run`.
- **A plain `send` after `send --new` continues the newest session**, not the first one.
- **`--timeout` applies to each turn** separately, so it no longer bounds the total. Keep the number of turns in
  the plan the user approves.
- **Sandboxes kept with an older fhvm ignore `--new`** and continue the old session without an error. If the
  sandbox was started before the user updated freehand-helper, start a new one. You can tell from
  `FHVM result <id> --turn N --json`: a fresh session's input tokens are close to a first turn's, not the sum of
  all earlier turns.
- **A kept sandbox holds its CPUs and memory** until `FHVM stop <id>`. Always stop it when the batch is done, and
  do not leave one running at the end of your turn unless the user wants more follow-ups.

Each turn has its own `result`, tokens and cost: `FHVM result <id> --turn N`. Report them per turn. Every `send`,
with or without `--new`, still needs the user's yes, unless the plan they approved listed those turns.

## Options worth knowing

| Option | Meaning |
|---|---|
| `--model claude-opus-5-5`, `--effort high`, `--provider anthropic` | Model settings. The provider defaults to `~/.freehand/config.json` on the machine fhvm runs on, else anthropic. |
| `--timeout 3600` | Wall-clock limit for the agent in seconds. Freehand has no hard cost cap in headless mode, so keep this sensible. |
| `--cpus 4 --mem 6144` | Sandbox size. |
| `--keep` | Keep the sandbox after the task. Then use `FHVM send <id> "follow-up"` (continues the same Freehand session), `FHVM send <id> --new "task"` (a fresh session in the same sandbox, see below), `FHVM shell <id> [cmd]`, and finally `FHVM stop <id>`. |
| `--lan` | Allow private/LAN addresses. By default the sandbox reaches only the public internet: not the host's services, the LAN or metadata IPs. |
| `--in-share` | Start in the first `--rw` folder instead of `/work`. |
| `FHVM_BACKEND=kvm\|container` | Environment variable to force a backend instead of the automatic choice. |

The API key comes from the environment (e.g. `ANTHROPIC_API_KEY`) or from the keys `freehand login` saved on the
machine fhvm runs on. With `--provider copilot` it is the user's GitHub token in `COPILOT_GITHUB_TOKEN`, and usage
comes out of their Copilot plan: `result` then reports tokens instead of a cost, and you report those.

Other commands: `FHVM list`, `FHVM status <id>`, `FHVM stop <id>`, `FHVM rm <id>` / `FHVM rm --finished`.

Each run directory (`~/.fhvm/runs/<id>/`) keeps `turns/<n>/events.jsonl` (Freehand's JSON event stream),
`activity.log`, `summary.md`, `result.json`, `session/` (Freehand's full transcript) and, for VMs, `serial.log`.

## What the boundary does and does not do

- Read-only shares cannot be written, even by root in the sandbox (QEMU `readonly=on` and Docker `:ro` for VMs,
  a read-only bind mount for containers).
- Private and LAN addresses are blocked by a firewall the agent cannot change: its processes have no `NET_ADMIN`
  capability, even through sudo.
- Read-write shares and `/out` are the user's real files. Review what came back before running or committing it,
  including `.git/hooks` and `.git/config` in a shared repo.
- The provider's API key is copied into the sandbox for the run, because the agent needs it to call the model.
  Treat anything run there as able to read that key. No other secrets enter it.
- The sandbox has internet access (it needs the model API), so it can send out anything it can read.
- The agent has passwordless sudo inside. With the kvm backend that is root in a throwaway VM. With the container
  backend it is root in a container: on macOS still inside Docker Desktop's VM, on Linux sharing the host kernel,
  which is a weaker boundary than a VM. Say so when you propose the container backend on Linux.
