#!/usr/bin/env python3
"""Runs inside the fhvm container (see Dockerfile, Dockerfile.agent, entry.sh). Stdlib only.

Two backends, chosen by FHVM_BACKEND:
    kvm        this container is the hypervisor host; the agent runs in a QEMU/KVM guest reached over SSH
    container  this container is the sandbox itself; the agent's commands run here (macOS, Linux without KVM)

    vmctl.py build    (kvm) build /images/base.qcow2: Ubuntu cloud image + Freehand, provisioned by cloud-init
    vmctl.py run      start the sandbox, run turn 1 of /vm/spec.json, collect, stop. With "keep": wait for the
                      host's requests instead: /vm/turns/<n>/request (follow-up turn n) and /vm/stop.request

Layout inside the container:
    /hv      this directory (read-only)          /images  base image + cloud image cache (kvm)
    /keys    the SSH key pair for the VM (kvm)    /vm      this run's directory on the host
    /shares/<i>  folders shared into the VM (kvm; the container backend mounts them at their guest paths)
    /out     the run's output folder
"""
import io
import json
import os
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import tarfile
import time

IMAGES, VM, KEYS = "/images", "/vm", "/keys"
BASE = f"{IMAGES}/base.qcow2"
CLOUD_URL = os.environ.get("FHVM_CLOUD_URL",
                           "https://cloud-images.ubuntu.com/noble/current/noble-server-cloudimg-amd64.img")
CLOUD_IMG = f"{IMAGES}/{os.path.basename(CLOUD_URL)}"
SSH_PORT = 2222
MAC = "52:54:00:12:34:56"     # fixed, so the netplan cloud-init wrote at build time matches every clone
GUEST_USER = "agent"
BACKEND = os.environ.get("FHVM_BACKEND", "kvm")


def log(*a):
    print("[vmctl]", *a, file=sys.stderr, flush=True)


def write_json(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, path)


def read_json(path, default=None):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def set_status(**kw):
    path = f"{VM}/status.json"
    st = read_json(path, {}) or {}
    st.update(kw)
    st["updated"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    write_json(path, st)


# ---------------------------------------------------------------- qemu

def qemu_cmd(disk, *, cpus, mem_mb, serial, extra_drives=(), shares=(), out=None, hostfwd=True):
    cmd = ["qemu-system-x86_64", "-machine", "q35,accel=kvm", "-cpu", "host",
           "-smp", str(cpus), "-m", str(mem_mb), "-display", "none", "-no-reboot",
           "-serial", f"file:{serial}", "-monitor", "none",
           "-drive", f"file={disk},if=virtio,format=qcow2,discard=unmap",
           "-device", "virtio-rng-pci"]
    for d in extra_drives:
        cmd += ["-drive", d]
    net = "user,id=n0"
    if hostfwd:
        net += f",hostfwd=tcp:127.0.0.1:{SSH_PORT}-:22"
    cmd += ["-netdev", net, "-device", f"virtio-net-pci,netdev=n0,mac={MAC}"]
    for i, sh in enumerate(shares):
        opt = f"local,path=/shares/{i},mount_tag=s{i},security_model=none,id=s{i}"
        if sh["mode"] == "ro":
            opt += ",readonly=on"
        cmd += ["-virtfs", opt]
    if out:
        cmd += ["-virtfs", "local,path=/out,mount_tag=out,security_model=none,id=out"]
    return cmd


# ---------------------------------------------------------------- build

USER_DATA = """#cloud-config
hostname: fhvm
users:
  - name: {user}
    uid: "1000"
    shell: /bin/bash
    groups: [sudo, adm]
    sudo: "ALL=(ALL) NOPASSWD:ALL"
    lock_passwd: true
    ssh_authorized_keys:
      - {pubkey}
ssh_pwauth: false
package_update: true
package_upgrade: false
packages: [git, curl, ca-certificates, build-essential, python3, python3-venv, python3-pip, jq, unzip, zip,
           ripgrep, tree, file, less, nano, rsync{extra_packages}]
write_files:
  - path: /etc/ssh/sshd_config.d/10-fhvm.conf
    content: |
      UseDNS no
      PasswordAuthentication no
runcmd:
  - [sh, -c, "echo FHVM_STAGE=packages-done > /dev/ttyS0"]
  - [runuser, -l, {user}, -c, "curl -LsSf https://astral.sh/uv/install.sh | sh"]
  - [runuser, -l, {user}, -c, "~/.local/bin/uv tool install --python 3.12 {spec}"]
{warm}  - [sh, -c, "echo FHVM_FREEHAND_VERSION=$(runuser -l {user} -c '~/.local/bin/freehand --version') > /dev/ttyS0"]
  - [sh, -c, "systemctl disable apt-daily.timer apt-daily-upgrade.timer unattended-upgrades.service snapd.service snapd.socket snapd.seeded.service 2>/dev/null || true"]
  - [sh, -c, "runuser -l {user} -c 'test -x ~/.local/bin/freehand' && echo FHVM_BUILD_OK > /dev/ttyS0 || echo FHVM_BUILD_FAILED > /dev/ttyS0"]
  - [touch, /etc/cloud/cloud-init.disabled]
  - [sh, -c, "apt-get clean; rm -rf /var/lib/apt/lists/*; fstrim -av || true"]
power_state:
  mode: poweroff
  delay: now
  timeout: 60
  condition: true
"""


def cmd_build(args):
    spec = os.environ.get("FHVM_FREEHAND_SPEC", "git+https://github.com/microsoft/FreeHand")
    extra = os.environ.get("FHVM_EXTRA_PACKAGES", "").strip()
    timeout = int(os.environ.get("FHVM_BUILD_TIMEOUT", "2400"))
    if not os.path.exists(CLOUD_IMG):
        log("downloading", CLOUD_URL)
        subprocess.run(["curl", "-fL", "--retry", "3", "-C", "-", "-o", CLOUD_IMG + ".part", CLOUD_URL], check=True)
        os.replace(CLOUD_IMG + ".part", CLOUD_IMG)
    work = f"{IMAGES}/build"
    shutil.rmtree(work, ignore_errors=True)
    os.makedirs(work)
    disk = f"{work}/base.qcow2"
    subprocess.run(["qemu-img", "convert", "-O", "qcow2", CLOUD_IMG, disk], check=True)
    subprocess.run(["qemu-img", "resize", disk, os.environ.get("FHVM_DISK_SIZE", "40G")], check=True,
                   stdout=subprocess.DEVNULL)
    pubkey = open(f"{KEYS}/id_ed25519.pub").read().strip()
    extra_packages = "".join(f", {p}" for p in extra.replace(",", " ").split())
    # With the copilot extra, fetch the Copilot SDK's runtime (~200 MB, into ~/.cache/copilot-sdk) now rather than in
    # every run. It downloads before checking the sign-in, so this needs no token and just reports "not signed in".
    warm = (f'  - [sh, -c, "runuser -l {GUEST_USER} -c \'~/.local/bin/freehand models --provider copilot\' '
            f'>/dev/null 2>&1; echo FHVM_COPILOT_RUNTIME=$(du -sh ~{GUEST_USER}/.cache/copilot-sdk 2>&1) '
            f'> /dev/ttyS0"]\n' if "copilot" in spec else "")
    with open(f"{work}/user-data", "w") as f:
        f.write(USER_DATA.format(user=GUEST_USER, pubkey=pubkey, spec=shlex.quote(spec),
                                 extra_packages=extra_packages, warm=warm))
    with open(f"{work}/meta-data", "w") as f:
        f.write(f"instance-id: fhvm-base-{int(time.time())}\nlocal-hostname: fhvm\n")
    subprocess.run(["cloud-localds", f"{work}/seed.iso", f"{work}/user-data", f"{work}/meta-data"], check=True)
    serial = f"{work}/serial.log"
    cmd = qemu_cmd(disk, cpus=os.cpu_count() or 2, mem_mb=4096, serial=serial, hostfwd=False,
                   extra_drives=[f"file={work}/seed.iso,if=virtio,format=raw,readonly=on"])
    log("provisioning the base VM (cloud-init: packages, uv, Freehand); serial log:", serial)
    started = time.time()
    proc = subprocess.Popen(cmd)
    seen = 0
    while proc.poll() is None:
        if time.time() - started > timeout:
            proc.kill()
            log(f"build timed out after {timeout}s; see {serial}")
            return 1
        time.sleep(5)
        try:
            with open(serial, errors="replace") as f:
                text = f.read()
        except OSError:
            continue
        for line in text[seen:].splitlines():
            if "FHVM_" in line or "Cloud-init" in line and "finished" in line:
                log(line.strip()[-160:])
        seen = len(text)
    text = open(serial, errors="replace").read()
    if "FHVM_BUILD_OK" not in text:
        log("build failed: no FHVM_BUILD_OK marker in", serial)
        return 1
    version = ""
    for line in text.splitlines():
        if "FHVM_FREEHAND_VERSION=" in line:
            version = line.split("FHVM_FREEHAND_VERSION=", 1)[1].strip()
    os.replace(disk, BASE)
    write_json(f"{IMAGES}/base.json", {"built": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "freehand": version,
                                       "spec": spec, "cloud_image": CLOUD_URL, "extra_packages": extra,
                                       "seconds": round(time.time() - started)})
    shutil.copy(serial, f"{IMAGES}/build-serial.log")
    shutil.rmtree(work, ignore_errors=True)
    log(f"base image ready ({version}) in {round(time.time() - started)}s")
    return 0


# ---------------------------------------------------------------- ssh helpers

SSH_OPTS = ["-i", f"{KEYS}/id_ed25519", "-p", str(SSH_PORT), "-o", "StrictHostKeyChecking=no",
            "-o", "UserKnownHostsFile=/dev/null", "-o", "LogLevel=ERROR", "-o", "BatchMode=yes",
            "-o", "ConnectTimeout=5", "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=8"]


def ssh_argv(remote_cmd):
    """argv that runs a shell command as the agent: over SSH in the VM, or right here in the container backend."""
    if BACKEND == "container":
        return ["bash", "-c", 'cd "$HOME" && ' + remote_cmd]      # as ssh would: relative paths from home
    return ["ssh", *SSH_OPTS, f"{GUEST_USER}@127.0.0.1", remote_cmd]


def ssh(remote_cmd, *, check=True, timeout=120, stdin=None, stdout=None, stderr=None, input=None):
    return subprocess.run(ssh_argv(remote_cmd), check=check, timeout=timeout, stdin=stdin, stdout=stdout,
                          stderr=stderr, input=input)


def put(path_in_guest, data: bytes, mode="644"):
    q = shlex.quote(path_in_guest)
    ssh(f"umask 077; mkdir -p $(dirname {q}); cat > {q}; chmod {mode} {q}", input=data)


def wait_ssh(deadline_s=240):
    t0 = time.time()
    while time.time() - t0 < deadline_s:
        try:
            with socket.create_connection(("127.0.0.1", SSH_PORT), timeout=2):
                pass
            r = ssh("true", check=False, timeout=15, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if r.returncode == 0:
                return time.time() - t0
        except (OSError, subprocess.TimeoutExpired):
            pass
        time.sleep(1)
    raise TimeoutError(f"the VM did not answer SSH within {deadline_s}s (see {VM}/serial.log)")


# ---------------------------------------------------------------- run

PREAMBLE = """[Environment note from the fhvm launcher, not part of the task]
You are running inside a disposable Ubuntu 24.04 {kind} created for this task only. You have passwordless
sudo{net}. Nothing on the requester's machine is visible to you except the folders listed here:
{folders}
Working directory: {workdir}
Put every file you produce for the requester in /out (subfolders are fine): it is the only place they collect
results from{rw_note}. Anything else you leave in the VM is deleted with it.
When you are done, end with a short plain-text summary: what you did, what you found or decided, and which files in
/out hold the results. That final message is handed back to the requester as the result of this task.
[Task]
"""


def preamble(spec):
    lines = []
    for sh in spec["shares"]:
        kind = "read-only" if sh["mode"] == "ro" else "read-write: changes go straight to the requester's files"
        lines.append(f"- {sh['guest']} ({kind})")
    lines.append("- /out (read-write, for results)")
    net = (" and internet access (public internet only: private/LAN addresses are blocked)"
           if not spec.get("lan") else " and network access")
    rw_note = (", besides the read-write folders above" if any(s["mode"] == "rw" for s in spec["shares"]) else "")
    kind = "container" if BACKEND == "container" else "virtual machine"
    return PREAMBLE.format(folders="\n".join(lines), workdir=spec["workdir"], net=net, rw_note=rw_note, kind=kind)


def mount_script(spec):
    w = shlex.quote(spec["workdir"])
    if BACKEND == "container":      # Docker already mounted the shares at their guest paths, and /out
        return f"mkdir -p {w} 2>/dev/null || sudo mkdir -p {w}; [ -w {w} ] || sudo chown {GUEST_USER}: {w} || true\n"
    lines = ["set -e"]
    opts = "trans=virtio,version=9p2000.L,msize=262144,cache=none"
    for i, sh in enumerate(spec["shares"]):
        g = shlex.quote(sh["guest"])
        ro = ",ro" if sh["mode"] == "ro" else ""
        lines.append(f"sudo mkdir -p {g} && (mountpoint -q {g} || sudo mount -t 9p -o {opts}{ro} s{i} {g})")
    lines.append(f"sudo mkdir -p /out && (mountpoint -q /out || sudo mount -t 9p -o {opts} out /out)")
    w = shlex.quote(spec["workdir"])
    lines.append(f"sudo mkdir -p {w}; [ -w {w} ] || sudo chown {GUEST_USER}: {w} 2>/dev/null || true")
    return "\n".join(lines) + "\n"


def turn_opts(n):
    """What `fhvm send` asked for this follow-up turn: model, effort, and new (start a fresh session)."""
    return (read_json(f"{VM}/turns/{n}/opts.json", {}) or {}) if n > 1 else {}


def fresh_session(n):
    return n == 1 or bool(turn_opts(n).get("new"))


def turn_script(spec, n):
    fh = ["freehand", "-p", "-", "--json"]
    opts = dict(spec)
    if not fresh_session(n):
        fh.append("-c")      # the session keeps its provider; model/effort may change per turn
        opts.pop("provider", None)
    opts.update({k: v for k, v in turn_opts(n).items() if k in ("model", "effort")})
    for flag, key in (("--provider", "provider"), ("--model", "model"), ("--effort", "effort")):
        if opts.get(key):
            fh += [flag, opts[key]]
    return f"""export PATH="$HOME/.local/bin:$PATH"
set -a; [ -f ~/.fhjob/secrets.env ] && . ~/.fhjob/secrets.env; set +a
cd {shlex.quote(spec['workdir'])}
exec {' '.join(shlex.quote(a) for a in fh)} < ~/.fhjob/turn-{n}.md
"""


def summarize(turn_dir):
    """Pull the final `result` event out of events.jsonl into result.json and summary.md."""
    result, text = None, []
    try:
        with open(f"{turn_dir}/events.jsonl", errors="replace") as f:
            for line in f:
                try:
                    ev = json.loads(line)
                except ValueError:
                    continue
                if ev.get("type") == "result":
                    result = ev
                elif ev.get("type") == "text":
                    text.append(ev.get("delta") or "")
    except OSError:
        pass
    if result is None:
        result = {"type": "result", "status": "no-result", "summary": "".join(text)[-4000:]}
    write_json(f"{turn_dir}/result.json", result)
    with open(f"{turn_dir}/summary.md", "w") as f:
        f.write((result.get("summary") or "").rstrip() + "\n")
    return result


def safe_extract(tf, dest):
    """Extract an untrusted tar into dest. Returns a list of skipped members (empty when all went in).

    Python 3.11.4+ has tarfile's "data" filter, which refuses absolute paths, "..", links that leave dest and device
    files. The kvm hypervisor image (Debian bookworm) ships 3.11.2, which lacks it, so there we check by hand and are
    stricter: only regular files and directories, with a relative path that stays inside dest, extracted one by one
    without the archive's owners, modes or times."""
    if hasattr(tarfile, "data_filter"):
        tf.extractall(dest, filter="data")
        return []
    root = os.path.realpath(dest)
    skipped = []
    for m in tf.getmembers():
        name = m.name
        parts = name.replace("\\", "/").split("/")
        target = os.path.realpath(os.path.join(root, name))
        if (not name or name.startswith(("/", "\\")) or os.path.isabs(name) or ".." in parts
                or not (m.isreg() or m.isdir())
                or not (target == root or target.startswith(root + os.sep))):
            skipped.append(name)
            continue
        if m.isdir():
            os.makedirs(target, exist_ok=True)
            continue
        os.makedirs(os.path.dirname(target), exist_ok=True)
        src = tf.extractfile(m)
        try:      # O_EXCL|O_NOFOLLOW: never write through anything already at that path
            fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o644)
        except OSError:
            skipped.append(name)
            continue
        with os.fdopen(fd, "wb") as f:
            shutil.copyfileobj(src, f)
    return skipped


def collect_session(turn_dir=None):
    """Copy the guest's Freehand session (transcript, config) to /vm/session for inspection.

    Best effort: a failure does not fail the turn. It is returned, appended to the turn's activity.log and recorded
    in turn.json as session_error, so it does not vanish into the container's stderr."""
    dest = f"{VM}/session"
    err = None
    try:
        p = subprocess.run(ssh_argv("tar -C ~/.freehand -cf - sessions 2>/dev/null"), capture_output=True,
                           timeout=180)
        if p.returncode != 0 or not p.stdout:
            err = f"no session found (tar exited {p.returncode})"
        else:
            shutil.rmtree(dest, ignore_errors=True)
            os.makedirs(dest)
            with tarfile.open(fileobj=io.BytesIO(p.stdout)) as tf:
                skipped = safe_extract(tf, dest)     # guest content is untrusted
            if skipped:
                err = f"skipped {len(skipped)} unsafe entries: {', '.join(map(repr, skipped[:5]))}"
    except Exception as e:      # noqa: BLE001 - collecting the transcript is best effort
        err = f"{type(e).__name__}: {e}"
    if err:
        msg = f"could not copy the session: {err}"
        log(msg)
        if turn_dir:
            try:
                with open(f"{turn_dir}/activity.log", "a") as f:
                    f.write(f"[fhvm] {msg}\n")
            except OSError:
                pass
    return err


def run_turn(spec, n):
    turn_dir = f"{VM}/turns/{n}"
    os.makedirs(turn_dir, exist_ok=True)
    task = open(f"{turn_dir}/task.md", encoding="utf-8").read()
    body = (preamble(spec) + task) if fresh_session(n) else task      # a fresh session needs the header again
    put(f".fhjob/turn-{n}.md", body.encode())
    put(f".fhjob/turn-{n}.sh", turn_script(spec, n).encode(), mode="700")
    set_status(phase="running", turn=n, turn_started=time.strftime("%Y-%m-%dT%H:%M:%S%z"))
    timeout = spec.get("timeout") or None
    t0 = time.time()
    status = "done"
    with open(f"{turn_dir}/events.jsonl", "wb") as out, open(f"{turn_dir}/activity.log", "wb") as err:
        proc = subprocess.Popen(ssh_argv(f"bash ~/.fhjob/turn-{n}.sh"), stdin=subprocess.DEVNULL,
                                stdout=out, stderr=err)
        try:
            rc = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            status = "timeout"
            log(f"turn {n} hit the {timeout}s timeout; interrupting Freehand")
            ssh("pkill -INT -f 'freehand -p' || true", check=False, timeout=30)
            try:
                rc = proc.wait(timeout=30)
            except subprocess.TimeoutExpired:
                ssh("pkill -KILL -f 'freehand -p' || true", check=False, timeout=30)
                proc.kill()
                rc = proc.wait()
    result = summarize(turn_dir)
    if status == "done" and rc != 0:
        status = "failed"
    result_status = result.get("status")
    session_error = collect_session(turn_dir)
    info = {"turn": n, "status": status, "exit_code": rc, "result_status": result_status,
            "seconds": round(time.time() - t0), "usage": result.get("usage"), "model": result.get("model")}
    if session_error:
        info["session_error"] = session_error
    write_json(f"{turn_dir}/turn.json", info)
    return info


def cmd_run(args):
    spec = read_json(f"{VM}/spec.json")
    if not spec:
        log("no /vm/spec.json")
        return 2
    keep = bool(spec.get("keep"))
    machine = Container() if BACKEND == "container" else Vm(spec)
    set_status(phase="booting", container=socket.gethostname(), backend=BACKEND)

    def on_term(*_):
        machine.shutdown()
        machine.cleanup()
        set_status(phase="stopped")
        sys.exit(143)

    signal.signal(signal.SIGTERM, on_term)
    final = "failed"
    try:
        boot_s = machine.start()
        set_status(phase="preparing", boot_seconds=round(boot_s, 1))
        ssh(mount_script(spec), stdout=subprocess.DEVNULL)
        secrets = f"{VM}/secrets.env"
        if os.path.exists(secrets):
            put(".fhjob/secrets.env", open(secrets, "rb").read(), mode="600")
            os.remove(secrets)     # the key now exists only inside the VM (and the WSL side it came from)
        info = run_turn(spec, 1)
        final = info["status"]
        set_status(phase="idle" if keep else "stopping", last_turn=info)
    except Exception as e:      # noqa: BLE001
        log("run failed:", e)
        set_status(phase="failed", error=str(e))
        machine.shutdown()
        machine.cleanup()
        return 1
    finally:
        try:
            os.remove(f"{VM}/secrets.env")
        except OSError:
            pass
    if keep:
        log("kept running; `fhvm send` for follow-ups, `fhvm stop` to end it")
        serve(spec, machine)
        machine.shutdown()
        machine.cleanup()
        set_status(phase="stopped")
        return 0
    machine.shutdown()
    machine.cleanup()
    set_status(phase=final)
    return 0 if final == "done" else 1


def serve(spec, machine):
    """Kept runs: carry out follow-up turns and the stop request that the host leaves in /vm.

    Follow-ups run here, as children of this process, never through `docker exec`: an exec'd process gets the
    container's full capability set (NET_ADMIN included, needed by entry.sh for the firewall), while this process
    tree had it removed from its bounding set. In the container backend the agent's commands, sudo included, must
    only ever descend from here, or sudo could flush the firewall."""
    n = 2
    while machine.alive():
        if os.path.exists(f"{VM}/stop.request"):
            return
        req = f"{VM}/turns/{n}/request"
        if os.path.exists(req):
            os.remove(req)
            info = run_turn(spec, n)
            set_status(phase="idle", last_turn=info)
            n += 1
            continue
        time.sleep(1)


class Vm:
    """KVM backend: a QEMU guest on a copy-on-write overlay of the base image."""

    def __init__(self, spec):
        self.spec, self.disk, self.qemu = spec, f"{VM}/disk.qcow2", None

    def start(self):
        if not os.path.exists(self.disk):
            subprocess.run(["qemu-img", "create", "-q", "-f", "qcow2", "-b", BASE, "-F", "qcow2", self.disk],
                           check=True)
        cmd = qemu_cmd(self.disk, cpus=self.spec.get("cpus", 2), mem_mb=self.spec.get("mem_mb", 4096),
                       serial=f"{VM}/serial.log", shares=self.spec["shares"], out=True)
        self.qemu = subprocess.Popen(cmd, stdout=open(f"{VM}/qemu.log", "wb"), stderr=subprocess.STDOUT)
        with open(f"{VM}/qemu.pid", "w") as f:
            f.write(str(self.qemu.pid))
        boot_s = wait_ssh()
        if self.qemu.poll() is not None:
            raise RuntimeError("QEMU exited during boot; see qemu.log")
        return boot_s

    def shutdown(self):
        if not self.qemu or self.qemu.poll() is not None:
            return
        try:
            ssh("sudo systemctl poweroff", check=False, timeout=20, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL)
        except subprocess.TimeoutExpired:
            pass
        try:
            self.qemu.wait(timeout=60)
        except subprocess.TimeoutExpired:
            self.qemu.kill()

    def alive(self):
        return self.qemu is not None and self.qemu.poll() is None

    def cleanup(self):
        """The overlay holds only the throwaway VM's own changes; results live in /out and /vm/session."""
        if os.environ.get("FHVM_KEEP_DISK") != "1":
            for f in ("disk.qcow2", "qemu.pid"):
                try:
                    os.remove(f"{VM}/{f}")
                except OSError:
                    pass


class Container:
    """Container backend: this container is the sandbox; it ends when this process does (docker run --rm)."""

    def start(self):
        return 0.0

    def shutdown(self):
        pass

    def alive(self):
        return True

    def cleanup(self):
        pass


def main(argv):
    if not argv:
        print(__doc__)
        return 2
    cmd, rest = argv[0], argv[1:]
    fn = {"build": cmd_build, "run": cmd_run}.get(cmd)
    if not fn:
        print(__doc__)
        return 2
    return fn(rest)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
