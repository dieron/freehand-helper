# The Claude Code skill

`skill/freehand-vm/SKILL.md` teaches Claude Code to delegate a task to Freehand through fhvm. Claude writes the task,
picks the shares, starts the run, follows it, checks the result and reports back. It works from Claude Code on
Windows (through WSL), macOS and Linux.

## Install

```bash
cp -r skill/freehand-vm ~/.claude/skills/                                        # macOS, Linux
```
```powershell
Copy-Item -Recurse -Force .\skill\freehand-vm $env:USERPROFILE\.claude\skills\   # Windows
```

How the skill finds `fhvm`:

- **Windows:** `fhvm` on the `PATH` inside WSL (in WSL: `ln -s /mnt/c/path/to/freehand-helper/fhvm
  ~/.local/bin/fhvm`). The skill calls `wsl.exe --exec bash -lc 'fhvm "$@"' fhvm ...` in the default distribution,
  which passes Windows paths through with their backslashes intact.
- **macOS and Linux:** `fhvm` on `PATH` (`ln -s "$PWD/fhvm" ~/.local/bin/fhvm`). Without it, Claude looks for the
  checkout or asks you where it is.

## Consent

The skill never runs on its own:

- Its frontmatter has `disable-model-invocation: true`, so Claude does not load it by itself however well a task
  fits. You start it with `/freehand-vm`, optionally followed by what you want done.
- Once invoked, it must show a plan and wait for an explicit yes before every `fhvm run`, `fhvm build`, `send` and
  `stop`. The plan lists the folders with read-only or read-write marked, the output folder, the model, effort,
  timeout, `--lan`, which sandbox (VM or container), and the task text. Only checking a run you already started
  (`wait`, `logs`, `result`, `list`, `status`) skips the question.

## What it is for

The skill lists when delegating to a sandbox pays off: untrusted code, messy unattended setup work, clean-room
checks, experiments, and parallel or second-opinion work. It also lists when it does not: anything needing your
credentials or local services, Windows- or macOS-specific or GUI work, tiny edits, weak models, and data that must
not leave the machine. In those cases Claude is told to say so instead of running it. On Linux without KVM, it
must point out that the container backend shares the host kernel.

## Example

```
/freehand-vm review ~/code/payments for injection bugs, report to ~/reviews/payments
```

Claude replies with a plan like:

```
- sandbox: kvm (fresh VM)
- share ~/code/payments read-only as /work/payments
- output: ~/reviews/payments
- claude-opus-5-5, effort high, timeout 3600 s, LAN blocked
- task: "Review /work/payments for SQL/command/template injection. For each finding write file:line,
  severity, an exploit sketch and a fix to /out/report.md ..."
Start it?
```

After your yes, it runs `fhvm run --detach ...`, waits in 9-minute slices, then reads `/out/report.md`, spot-checks
the findings and reports with the cost.
