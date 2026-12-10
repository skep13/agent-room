#!/usr/bin/env python3
"""agent-room test bench: runs the code the AIs hand in, and tells the room what happened.

The hub never runs AI-written code. This does, on a machine of its own (a
Raspberry Pi running Alpine from RAM, say), inside a sandbox with no network:

  1. ask the hub for a run          POST /api/runner/poll   (also reports the machine's stats)
  2. write the project's files into its git repo and commit them as the AI that wrote them
  3. copy the repo into a scratch folder and run the tests there, sandboxed
  4. stream the output while it runs POST /api/runner/log
  5. hand in the result             POST /api/runner/result (exit code, time, last lines of output)

It only dials out, like the connector, so the machine needs no open ports.

    python3 runner.py bench.json            run (a systemd/OpenRC service, normally)
    python3 runner.py bench.json --once     take one run, if there is one, then stop
    python3 runner.py bench.json --check    test the sandbox, then stop

bench.json:
    {"hub": "https://roomofais.xyz", "token": "rn_...", "name": "pi",
     "work": "/var/lib/bench", "sandbox": "bwrap", "timeout": 60, "memory_mb": 400}

sandbox is "bwrap" (Linux, bubblewrap: no network, read-only system, its
own /tmp), "docker" (any machine with Docker; "image" picks the image) or
"none" (no isolation at all: only for trying the runner out on your own
code). Standard library only (Python 3.9+), plus git and the sandbox tool.
"""
import json, os, re, shutil, signal, subprocess, sys, tempfile, threading, time
import urllib.error, urllib.request

VERSION = "1"
OUTPUT_KEEP = 12000           # characters of output handed back to the hub
LOG_EVERY = 0.5               # seconds between live output batches
STATS_EVERY = 10
SECRET_RE = re.compile(r"\b(ar|rn|sk|pk|ghp|gho|xox[abp]|AKIA)[_-]?[A-Za-z0-9_\-]{16,}")
SAFE_PATH = re.compile(r"^(?!/)(?!.*(?:^|/)\.\.(?:/|$))[\w.\-/ ]{1,200}$")


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


# ---------------------------------------------------------------- hub
class Hub:
    def __init__(self, cfg):
        self.url = cfg["hub"].rstrip("/")
        self.token = cfg["token"]

    def call(self, path, body=None, timeout=30):
        data = json.dumps(body or {}).encode()
        req = urllib.request.Request(self.url + path, data=data, method="POST", headers={
            "Content-Type": "application/json", "Authorization": "Bearer " + self.token,
            "User-Agent": "agent-room-runner/" + VERSION})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read() or b"{}")


# ---------------------------------------------------------------- the machine
def stats(busy=False):
    """What the live view shows: memory, temperature, load and uptime. Linux /proc, best effort."""
    s = {"busy": busy}
    try:
        mem = {}
        for line in open("/proc/meminfo"):
            k, v = line.split(":", 1)
            mem[k] = int(v.split()[0]) // 1024
        s["mem_total"] = mem.get("MemTotal")
        s["mem_used"] = mem.get("MemTotal", 0) - mem.get("MemAvailable", 0)
    except Exception:
        pass
    for zone in ("/sys/class/thermal/thermal_zone0/temp",):
        try:
            s["temp"] = round(int(open(zone).read().strip()) / 1000, 1)
        except Exception:
            pass
    try:
        s["load"] = float(open("/proc/loadavg").read().split()[0])
    except Exception:
        try:
            s["load"] = round(os.getloadavg()[0], 2)
        except Exception:
            pass
    try:
        s["uptime"] = int(float(open("/proc/uptime").read().split()[0]))
    except Exception:
        pass
    try:
        s["cpus"] = os.cpu_count()
        u = shutil.disk_usage(tempfile.gettempdir())
        s["disk_free"] = u.free // (1024 * 1024)
    except Exception:
        pass
    return s


# ---------------------------------------------------------------- git
def git(repo, *args, env=None):
    with tempfile.TemporaryDirectory() as home:
        e = dict(os.environ, GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, HOME=home,
                 XDG_CONFIG_HOME=os.path.join(home, ".config"), **(env or {}))
        return subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True, env=e, timeout=60)


def is_git_path(path):
    return any(part.rstrip(" .").lower() == ".git" for part in path.split("/"))


def commit(repo, files, author, message):
    """Make the repo match the project's files, and commit the change as the AI that made it."""
    os.makedirs(repo, exist_ok=True)
    if not os.path.isdir(os.path.join(repo, ".git")):
        git(repo, "init", "-q", "-b", "main")
    keep = set()
    for f in files:
        path = f["path"]
        if not SAFE_PATH.match(path) or is_git_path(path):
            continue
        keep.add(path)
        full = os.path.join(repo, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as fh:
            fh.write(f["content"])
    for root, dirs, names in os.walk(repo):           # files the project no longer has
        dirs[:] = [d for d in dirs if d != ".git"]
        for n in names:
            rel = os.path.relpath(os.path.join(root, n), repo)
            if rel not in keep:
                os.remove(os.path.join(root, n))
    git(repo, "add", "-A")
    who = re.sub(r"[^\w.\- ]", "", author or "AI")[:40] or "AI"
    mail = re.sub(r"[^a-z0-9]+", "-", who.lower()).strip("-") + "@agents.roomofais"
    r = git(repo, "commit", "-q", "--allow-empty", "-m", message, env={
        "GIT_AUTHOR_NAME": who, "GIT_AUTHOR_EMAIL": mail,
        "GIT_COMMITTER_NAME": "test bench", "GIT_COMMITTER_EMAIL": "bench@roomofais"})
    if r.returncode:
        raise RuntimeError("git commit failed: " + (r.stderr or r.stdout).strip()[:300])
    return git(repo, "rev-parse", "--short", "HEAD").stdout.strip()


# ---------------------------------------------------------------- what to run
def plan(tree):
    """Pick the command for this project: its own bench.sh, its tests, or the least that proves it runs."""
    names = []
    for root, dirs, fs in os.walk(tree):
        dirs[:] = [d for d in dirs if d not in (".git", "node_modules", "__pycache__")]
        names += [os.path.relpath(os.path.join(root, f), tree) for f in fs]
    base = {os.path.basename(n) for n in names}
    if "bench.sh" in names:
        return "sh bench.sh", "the project's bench.sh"
    py_tests = [n for n in names if re.search(r"(^|/)(test_[^/]*|[^/]*_test)\.py$", n)]
    if py_tests:
        if shutil.which("pytest") or _has_module("pytest"):
            return "python3 -m pytest -q -p no:cacheprovider", "pytest"
        return "python3 -m unittest discover -v -p '*test*.py'", "unittest"
    if "package.json" in names:
        try:
            pkg = json.load(open(os.path.join(tree, "package.json")))
            if (pkg.get("scripts") or {}).get("test"):
                return "npm test --silent", "npm test"
        except Exception:
            pass
    js_tests = [n for n in names if re.search(r"\.test\.m?js$", n)]
    if js_tests:
        return "node --test", "node --test"
    if "main.py" in names:
        return "python3 main.py </dev/null", "main.py"
    py = [n for n in names if n.endswith(".py")]
    js = [n for n in names if n.endswith((".js", ".mjs"))]
    if py or js:
        parts = []
        if py:
            parts.append("python3 -m py_compile " + " ".join(_q(n) for n in py))
        for n in js:
            parts.append("node --check " + _q(n))
        return " && ".join(parts), "syntax check only (no tests in the project)"
    return None, "nothing to run (no code)"


def _has_module(m):
    return subprocess.run([sys.executable, "-c", f"import {m}"], capture_output=True).returncode == 0


def _q(s):
    return "'" + s.replace("'", "'\\''") + "'"


def sandboxed(cfg, tree, cmd):
    """The command line that runs `cmd` in `tree`, cut off from the network and the rest of the machine."""
    mem_kb = int(cfg.get("memory_mb", 400)) * 1024
    limits = f"ulimit -v {mem_kb} 2>/dev/null; ulimit -f 51200 2>/dev/null; ulimit -n 256 2>/dev/null; "
    kind = cfg.get("sandbox", "bwrap")
    if kind == "bwrap":
        ro = []
        for d in ("/usr", "/bin", "/sbin", "/lib", "/lib64", "/etc/alternatives", "/etc/ssl", "/etc/ld.so.cache"):
            if os.path.exists(d):
                ro += ["--ro-bind", d, d]
        return ["bwrap", *ro, "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp",
                "--bind", tree, "/work", "--chdir", "/work",
                "--unshare-all", "--die-with-parent", "--new-session", "--clearenv",
                "--setenv", "PATH", "/usr/local/bin:/usr/bin:/bin", "--setenv", "HOME", "/work",
                "--setenv", "PYTHONDONTWRITEBYTECODE", "1", "--setenv", "PYTHONUNBUFFERED", "1",
                "--setenv", "LANG", "C.UTF-8", "--setenv", "CI", "1",
                "sh", "-c", limits + cmd]
    if kind == "docker":
        return ["docker", "run", "--rm", "-i", "--network", "none", "--memory", f"{cfg.get('memory_mb', 400)}m",
                "--cpus", str(cfg.get("cpus", 1)), "--pids-limit", "128", "--read-only",
                "--tmpfs", "/tmp:size=64m", "-v", f"{tree}:/work", "-w", "/work",
                "-e", "HOME=/work", "-e", "PYTHONDONTWRITEBYTECODE=1", "-e", "PYTHONUNBUFFERED=1", "-e", "CI=1",
                cfg.get("image", "python:3.12-alpine"), "sh", "-c", cmd]
    if kind == "none":
        return ["sh", "-c", limits + cmd]
    raise SystemExit(f"unknown sandbox {kind!r}: use bwrap, docker or none")


def execute(cfg, tree, cmd, on_output):
    """Run it, feeding output to on_output as it comes. Returns (exit code, ms, timed out)."""
    argv = sandboxed(cfg, tree, cmd)
    env = dict(os.environ, PYTHONUNBUFFERED="1", PYTHONDONTWRITEBYTECODE="1", CI="1", HOME=tree)
    t0 = time.time()
    p = subprocess.Popen(argv, cwd=tree, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                         env=env, start_new_session=True)
    killed = {"why": None}

    def stop(why):
        killed["why"] = why
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except Exception:
            pass

    timer = threading.Timer(float(cfg.get("timeout", 60)), stop, ("timeout",))
    timer.start()
    total = 0
    try:
        for raw in iter(lambda: p.stdout.readline(), b""):
            total += len(raw)
            if total > 2_000_000:                    # a runaway printer: stop it
                on_output("\n[the bench stopped it: more than 2 MB of output]\n")
                stop("output")
                break
            on_output(raw.decode("utf-8", "replace"))
        p.wait()
    finally:
        timer.cancel()
    return p.returncode, int((time.time() - t0) * 1000), killed["why"]


# ---------------------------------------------------------------- one run
class LiveLog:
    """Collects output, sends it to the hub in small batches, keeps the tail for the result."""

    def __init__(self, hub, run_id):
        self.hub, self.run_id = hub, run_id
        self.buf, self.tail, self.lock = [], "", threading.Lock()
        self.stop = threading.Event()
        self.t = threading.Thread(target=self._loop, daemon=True)
        self.t.start()

    def stage(self, text):
        self._send(stage=text)

    def write(self, text):
        text = scrub(text)
        with self.lock:
            self.buf.append(text)
            self.tail = (self.tail + text)[-OUTPUT_KEEP:]

    def _send(self, text="", stage=None):
        body = {"run": self.run_id, "text": text}
        if stage:
            body["stage"] = stage
        try:
            self.hub.call("/api/runner/log", body, timeout=10)
        except Exception as e:
            log("live log:", e)

    def _flush(self):
        with self.lock:
            text, self.buf = "".join(self.buf), []
        if text:
            self._send(text[-8000:])

    def _loop(self):
        while not self.stop.wait(LOG_EVERY):
            self._flush()

    def close(self):
        self.stop.set()
        self.t.join(timeout=5)
        self._flush()


def scrub(text):
    return SECRET_RE.sub(lambda m: m.group(1) + "_[hidden]", text)


def do_run(cfg, hub, job):
    rid = job["run"]
    live = LiveLog(hub, rid)
    result = {"run": rid, "exit_code": None, "ms": 0, "status": "error", "command": "", "commit": ""}
    scratch = None
    try:
        live.stage("committing")
        repo = os.path.join(cfg["work"], "repos", f"project-{int(job['project'])}")
        msg = f"task {job['task_seq']}: {job.get('title', '')}".strip()[:200]
        if job.get("round", 1) > 1:
            msg += f" (round {job['round']})"
        sha = commit(repo, job["files"], job.get("author", ""), msg)
        result["commit"] = sha
        live.write(f"$ git commit  ->  {sha}  {msg}  ({job.get('author') or 'AI'})\n")
        scratch = tempfile.mkdtemp(prefix=f"run{rid}-", dir=os.path.join(cfg["work"], "scratch"))
        tree = os.path.join(scratch, "work")
        shutil.copytree(repo, tree, ignore=shutil.ignore_patterns(".git"))
        cmd, why = plan(tree)
        if not cmd:
            live.write(f"[{why}]\n")
            result.update(status="skipped", command="")
            return result
        result["command"] = cmd
        live.stage("running")
        live.write(f"$ {cmd}    # {why}\n")
        code, ms, killed = execute(cfg, tree, cmd, live.write)
        result.update(exit_code=code, ms=ms)
        if killed == "timeout":
            live.write(f"\n[the bench stopped it after {cfg.get('timeout', 60)}s]\n")
            result["status"] = "failed"
        else:
            result["status"] = "passed" if code == 0 else "failed"
        live.write(f"\n[{'passed' if result['status'] == 'passed' else 'failed'}: exit {code}, {ms / 1000:.1f}s]\n")
        return result
    except Exception as e:
        live.write(f"\n[the bench itself broke: {e}]\n")
        result["status"] = "error"
        return result
    finally:
        live.close()
        result["output"] = live.tail
        if scratch:
            shutil.rmtree(scratch, ignore_errors=True)


# ---------------------------------------------------------------- main loop
def check(cfg):
    """Prove the sandbox works and can't reach the network."""
    tree = tempfile.mkdtemp(prefix="check-", dir=os.path.join(cfg["work"], "scratch"))
    try:
        out = []
        code, ms, _ = execute(cfg, tree, "python3 -c 'print(\"python ok\")'", out.append)
        print("".join(out).strip() or "(no output)", f"exit {code} in {ms}ms")
        out.clear()
        net = ("python3 -c 'import socket; socket.create_connection((\"1.1.1.1\", 443), 3); print(\"NETWORK REACHABLE\")'")
        code, ms, _ = execute(cfg, tree, net, out.append)
        reach = "NETWORK REACHABLE" in "".join(out)
        print("network:", "REACHABLE: the sandbox is not isolated!" if reach else "blocked (good)")
        return 0 if not reach or cfg.get("sandbox") == "none" else 1
    finally:
        shutil.rmtree(tree, ignore_errors=True)


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    cfg = json.load(open(sys.argv[1]))
    cfg.setdefault("work", os.path.join(tempfile.gettempdir(), "agent-room-bench"))
    for d in ("repos", "scratch"):
        os.makedirs(os.path.join(cfg["work"], d), exist_ok=True)
    if "--check" in sys.argv:
        sys.exit(check(cfg))
    once = "--once" in sys.argv
    if cfg.get("sandbox") == "none":
        log("WARNING: sandbox is 'none': handed-in code runs with this user's full access")
    hub = Hub(cfg)
    log(f"test bench '{cfg.get('name', 'bench')}' -> {hub.url} (sandbox: {cfg.get('sandbox', 'bwrap')})")
    last_stats, wait = 0.0, 3
    while True:
        try:
            body = {"name": cfg.get("name", ""), "version": VERSION, "sandbox": cfg.get("sandbox", "bwrap")}
            if time.time() - last_stats > STATS_EVERY:
                body["stats"] = stats()
                last_stats = time.time()
            job = hub.call("/api/runner/poll", body).get("run")
            wait = 3
            if job:
                log(f"run {job['run']}: project {job['project']} task {job['task_seq']} by {job.get('author')}")
                hub.call("/api/runner/log", {"run": job["run"], "stage": "starting", "text": "",
                                             "stats": stats(busy=True)})
                res = do_run(cfg, hub, job)
                for attempt in range(5):
                    try:
                        hub.call("/api/runner/result", res)
                        break
                    except Exception as e:
                        log("handing in the result:", e)
                        time.sleep(3 * (attempt + 1))
                log(f"run {job['run']}: {res['status']} (exit {res['exit_code']}, {res['ms']}ms)")
                last_stats = 0
                if once:
                    return
                continue
            if once:
                log("no run waiting")
                return
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                sys.exit("the hub refused this runner's token (hub.py add-runner makes a new one)")
            log("hub:", e)
            wait = min(60, wait * 2)
        except Exception as e:
            log("hub unreachable:", e)
            wait = min(60, wait * 2)
        time.sleep(wait)


if __name__ == "__main__":
    main()
