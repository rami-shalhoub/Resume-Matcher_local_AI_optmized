#!/usr/bin/env python3
"""Resume Matcher fork helper: start the app, update from upstream, roll back.

Works on Linux, macOS and Windows (Python 3.9+, stdlib only).
Run from the repo with `scripts/resume-matcher` (POSIX), `scripts\\resume-matcher.cmd`
(Windows), or put the `scripts/` folder on PATH.
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Iterable, Optional

SNAPSHOT_PREFIX = "rm-backup/"
TIMESTAMP_RE = re.compile(r"^(\d{8}-\d{6})$")
MIN_TIMEOUT_MINUTES = 1
MAX_TIMEOUT_MINUTES = 30

BACKEND_ENV_KEYS = ("REQUEST_TIMEOUT_SECONDS", "LOCAL_LLM_TIMEOUT_SECONDS")
FRONTEND_TIMEOUT_KEY = "NEXT_PUBLIC_REQUEST_TIMEOUT_MS"


# --------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------

def repo_root(explicit: Optional[str]) -> Path:
    if explicit:
        return Path(explicit).expanduser().resolve()
    env_root = os.environ.get("RM_ROOT")
    if env_root:
        return Path(env_root).expanduser().resolve()
    return Path(__file__).resolve().parent.parent


def run(
    cmd: Iterable[str],
    cwd: Optional[Path] = None,
    env: Optional[dict] = None,
    check: bool = False,
    capture: bool = True,
) -> subprocess.CompletedProcess:
    """Run a command, echoing it first."""
    cmd = [str(part) for part in cmd]
    print("  $ " + " ".join(cmd), flush=True)
    kwargs = {
        "cwd": str(cwd) if cwd else None,
        "env": env,
        "text": True,
    }
    if capture:
        kwargs["stdout"] = subprocess.PIPE
        kwargs["stderr"] = subprocess.STDOUT
    proc = subprocess.run(cmd, **kwargs)
    if check and proc.returncode != 0:
        raise SystemExit(f"command failed ({proc.returncode}): {' '.join(cmd)}")
    return proc


def output(cmd: Iterable[str], cwd: Optional[Path] = None) -> str:
    proc = subprocess.run(
        [str(part) for part in cmd],
        cwd=str(cwd) if cwd else None,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    )
    return proc.stdout.strip()


def which_or_die(name: str) -> str:
    found = shutil.which(name)
    if not found:
        raise SystemExit(
            f"'{name}' was not found on PATH. Install it and reopen your terminal."
        )
    return found


def log_dir() -> Path:
    override = os.environ.get("RM_LOG_DIR")
    if override:
        path = Path(override).expanduser()
    elif os.name != "nt" and Path("/tmp/opencode").is_dir():
        path = Path("/tmp/opencode")
    else:
        path = Path(tempfile.gettempdir()) / "resume-matcher"
    path.mkdir(parents=True, exist_ok=True)
    return path


def port_in_use(port: int, host: str = "127.0.0.1") -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.4)
        return sock.connect_ex((host, port)) == 0


def frontend_port(root: Path) -> int:
    env_file = root / "apps" / "backend" / ".env"
    base_url = ""
    if env_file.is_file():
        for line in env_file.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("FRONTEND_BASE_URL="):
                base_url = line.split("=", 1)[1].strip()
    match = re.search(r":(\d+)", base_url)
    return int(match.group(1)) if match else 3000


def read_env_value(path: Path, key: str) -> Optional[str]:
    if not path.is_file():
        return None
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        stripped = line.strip()
        if stripped.startswith("#") or "=" not in stripped:
            continue
        name, value = stripped.split("=", 1)
        if name.strip() == key:
            return value.strip()
    return None


def upsert_env(path: Path, values: dict[str, str], header: Optional[str] = None) -> None:
    """Set keys in an env file, keeping comments and order; append if missing."""
    lines: list[str] = []
    if path.is_file():
        lines = path.read_text(encoding="utf-8").splitlines()
    elif header:
        lines = header.splitlines()

    remaining = dict(values)
    for index, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("#") or "=" not in stripped:
            continue
        name = stripped.split("=", 1)[0].strip()
        if name in remaining:
            lines[index] = f"{name}={remaining.pop(name)}"

    if remaining:
        if lines and lines[-1].strip():
            lines.append("")
        for name, value in remaining.items():
            lines.append(f"{name}={value}")

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


# --------------------------------------------------------------------------
# Dependencies and Node version
# --------------------------------------------------------------------------

def sync_deps(root: Path, force: bool = False) -> bool:
    """Install deps when lockfiles are newer than the installed tree.

    Returns True when something was installed, so callers can drop the
    Next.js cache built against the old dependency tree.
    """
    frontend = root / "apps" / "frontend"
    backend = root / "apps" / "backend"
    changed = False

    lock = frontend / "package-lock.json"
    installed = frontend / "node_modules" / ".package-lock.json"
    node_modules = frontend / "node_modules"
    if lock.is_file() and (
        force
        or not node_modules.is_dir()
        or not installed.is_file()
        or lock.stat().st_mtime > installed.stat().st_mtime
    ):
        print("→ frontend dependencies out of date, running npm install…")
        npm = which_or_die("npm")
        result = run([npm, "install", "--no-audit", "--no-fund"], cwd=frontend)
        if result.returncode != 0:
            raise SystemExit("npm install failed")
        changed = True

    if (backend / "uv.lock").is_file():
        needs_sync = force or not (backend / ".venv").is_dir()
        if not needs_sync:
            uv = which_or_die("uv")
            check = subprocess.run(
                [uv, "sync", "--check"],
                cwd=str(backend),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            needs_sync = check.returncode != 0
        if needs_sync:
            print("→ backend dependencies out of date, running uv sync…")
            uv = which_or_die("uv")
            result = run([uv, "sync"], cwd=backend)
            if result.returncode != 0:
                raise SystemExit("uv sync failed")
            changed = True

    return changed


def node_env(root: Path) -> dict:
    """Return env with the repo-required Node version first on PATH, if present."""
    env = os.environ.copy()
    package = root / "apps" / "frontend" / "package.json"
    if not package.is_file():
        return env
    match = re.search(r'"node"\s*:\s*"(\d+\.\d+\.\d+)"', package.read_text(encoding="utf-8"))
    if not match:
        return env
    required = match.group(1)
    current = shutil.which("node")
    if not current:
        raise SystemExit("Node.js is not installed or not on PATH.")

    current_version = output([current, "-v"]).lstrip("v")
    if current_version.split(".")[0] == required.split(".")[0]:
        return env

    nvm_dir = Path(os.environ.get("NVM_DIR", Path.home() / ".nvm"))
    candidate = nvm_dir / "versions" / "node" / f"v{required}" / "bin"
    if (candidate / "node").is_file() or (candidate / "node.exe").is_file():
        env["PATH"] = str(candidate) + os.pathsep + env.get("PATH", "")
        print(f"→ using Node {required} (repo requirement)")
        return env

    print(
        f"warning: this repo asks for Node {required}, but {current_version} is active.\n"
        f"         Install it with: nvm install {required} && nvm use {required}",
        file=sys.stderr,
    )
    return env


def clear_next_cache(root: Path, frontend_port_number: int) -> None:
    """Drop .next unless a dev server is still using it."""
    next_dir = root / "apps" / "frontend" / ".next"
    if not next_dir.is_dir():
        return
    if port_in_use(frontend_port_number):
        print(
            "note: a dev server is running; restart it so the new dependencies load.",
            file=sys.stderr,
        )
        return
    print("→ clearing stale Next.js cache (.next)…")
    shutil.rmtree(next_dir, ignore_errors=True)


# --------------------------------------------------------------------------
# Timeout configuration
# --------------------------------------------------------------------------

def set_timeout(root: Path, minutes: int) -> None:
    if not (MIN_TIMEOUT_MINUTES <= minutes <= MAX_TIMEOUT_MINUTES):
        raise SystemExit(
            f"--timeout must be between {MIN_TIMEOUT_MINUTES} and "
            f"{MAX_TIMEOUT_MINUTES} minutes."
        )
    seconds = minutes * 60
    backend_env = root / "apps" / "backend" / ".env"
    frontend_env = root / "apps" / "frontend" / ".env.local"

    if not backend_env.is_file():
        raise SystemExit(
            f"Missing {backend_env}. Copy apps/backend/.env.sample to .env first "
            "(see SETUP.md)."
        )

    old_seconds = read_env_value(backend_env, "REQUEST_TIMEOUT_SECONDS") or "240"
    old_local = read_env_value(backend_env, "LOCAL_LLM_TIMEOUT_SECONDS") or "300"
    old_ms = read_env_value(frontend_env, FRONTEND_TIMEOUT_KEY) or "240000"
    upsert_env(backend_env, {key: str(seconds) for key in BACKEND_ENV_KEYS})
    upsert_env(
        frontend_env,
        {FRONTEND_TIMEOUT_KEY: str(seconds * 1000)},
        header=(
                    "# Resume Matcher frontend configuration\n"
                    "# Written by scripts/resume-matcher.py; safe to edit by hand."
                ),
    )

    print(
        f"→ AI timeout set to {minutes} min ({seconds}s)\n"
        f"  backend  REQUEST_TIMEOUT_SECONDS: {old_seconds} -> {seconds}\n"
        f"  backend  LOCAL_LLM_TIMEOUT_SECONDS: {old_local} -> {seconds}\n"
        f"  frontend {FRONTEND_TIMEOUT_KEY}: {old_ms} -> {seconds * 1000}\n"
        "  (a running dev server picks this up after a restart)"
    )


# --------------------------------------------------------------------------
# Git snapshots / update / rollback
# --------------------------------------------------------------------------

def git(root: Path, *args: str) -> str:
    return output(["git", "-C", str(root), *args])


def git_run(root: Path, *args: str) -> int:
    return run(["git", "-C", str(root), *args]).returncode


def ensure_clean(root: Path) -> None:
    status = git(root, "status", "--porcelain")
    if status:
        print("Working tree has uncommitted changes. Commit or stash them first:", file=sys.stderr)
        print(status, file=sys.stderr)
        raise SystemExit(1)


def current_branch(root: Path) -> str:
    branch = git(root, "branch", "--show-current")
    if not branch:
        raise SystemExit("Detached HEAD; check out a branch first.")
    return branch


def make_snapshot(root: Path) -> str:
    branch = current_branch(root)
    timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    name = f"{SNAPSHOT_PREFIX}{timestamp}/{branch}"
    if git_run(root, "branch", name, "HEAD") != 0:
        raise SystemExit(f"Could not create snapshot branch {name}.")
    return name


def snapshot_list(root: Path) -> list[str]:
    raw = git(root, "for-each-ref", "--format=%(refname:short)", f"refs/heads/{SNAPSHOT_PREFIX}")
    rows: list[tuple[str, str]] = []
    for name in filter(None, raw.splitlines()):
        first = name[len(SNAPSHOT_PREFIX):].split("/", 1)[0]
        if TIMESTAMP_RE.match(first):
            timestamp = first
        else:  # old scheme: rm-backup/<branch>/<timestamp>
            timestamp = name.rsplit("/", 1)[-1]
        rows.append((timestamp, name))
    return [name for _, name in sorted(rows, reverse=True)]


def branch_of_snapshot(name: str) -> str:
    rest = name[len(SNAPSHOT_PREFIX):]
    first = rest.split("/", 1)[0]
    if TIMESTAMP_RE.match(first):
        return rest.split("/", 1)[1]
    return rest.rsplit("/", 1)[0]


def resolve_snapshot(root: Path, requested: Optional[str]) -> str:
    snapshots = snapshot_list(root)
    if not snapshots:
        raise SystemExit("No rollback snapshots found. Run --update to create one.")

    if not requested or requested in ("last", "latest"):
        return snapshots[0]

    candidate = requested if requested.startswith(SNAPSHOT_PREFIX) else SNAPSHOT_PREFIX + requested
    if candidate in snapshots:
        return candidate

    matches = [name for name in snapshots if requested in name]
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        print(f"'{requested}' matches several snapshots:", file=sys.stderr)
        for name in matches:
            print(f"  {name}", file=sys.stderr)
        raise SystemExit(1)

    print(f"No such snapshot: {requested}", file=sys.stderr)
    print("Available snapshots:", file=sys.stderr)
    for name in snapshots:
        print(f"  {name}", file=sys.stderr)
    raise SystemExit(1)


def cmd_backups(root: Path) -> None:
    snapshots = snapshot_list(root)
    if not snapshots:
        print("No snapshots yet (--update creates one).")
        return
    for name in snapshots:
        print(f"{name:<58} {git(root, 'rev-parse', '--short', name)}")


def cmd_update(root: Path, frontend_port_number: int) -> None:
    ensure_clean(root)
    branch = current_branch(root)

    print("→ fetching upstream…")
    if git_run(root, "fetch", "upstream", "--prune") != 0:
        raise SystemExit("git fetch upstream failed")

    snapshot = make_snapshot(root)
    print(f"→ snapshot branch: {snapshot}")

    if branch == "main":
        if git_run(root, "merge", "--ff-only", "upstream/main") != 0:
            raise SystemExit("main has diverged from upstream; resolve it manually.")
    else:
        print("→ updating main…")
        if git_run(root, "fetch", "upstream", "main:main") != 0:
            print("note: could not fast-forward local main; continuing.", file=sys.stderr)
        print(f"→ rebasing {branch} onto upstream/main…")
        if git_run(root, "rebase", "upstream/main") != 0:
            print(
                "\nRebase stopped (conflicts). Options:\n"
                "  git rebase --continue   # after fixing the files\n"
                "  git rebase --abort      # back out\n"
                f"  scripts/resume-matcher --rollback {snapshot} --yes\n",
                file=sys.stderr,
            )
            raise SystemExit(1)

    changed = sync_deps(root, force=True)
    if changed:
        clear_next_cache(root, frontend_port_number)

    print(f"Done: {branch} is on top of upstream/main.")
    print("Start it with: resume-matcher")


def cmd_rollback(root: Path, requested: Optional[str], assume_yes: bool, frontend_port_number: int) -> None:
    ensure_clean(root)
    snapshot = resolve_snapshot(root, requested)
    branch = branch_of_snapshot(snapshot)

    print(f"Snapshot : {snapshot}")
    print(f"Restores : {branch} -> {git(root, 'rev-parse', '--short', snapshot)}")
    print("\nAvailable snapshots:")
    for name in snapshot_list(root):
        print(f"  {name}")

    if not assume_yes:
        answer = input(f"\nReset {branch} to this snapshot? [y/N] ").strip().lower()
        if answer not in ("y", "yes"):
            print("Cancelled.")
            return

    if git_run(root, "checkout", branch) != 0:
        raise SystemExit(f"Could not check out {branch}.")
    if git_run(root, "reset", "--hard", snapshot) != 0:
        raise SystemExit(f"Could not reset {branch} to {snapshot}.")

    print("→ syncing dependencies for the restored version…")
    try:
        changed = sync_deps(root, force=True)
    except SystemExit as exc:
        print(f"warning: dependency sync failed: {exc}", file=sys.stderr)
        changed = False
    if changed:
        clear_next_cache(root, frontend_port_number)

    print(f"Rolled back {branch} to {snapshot}.")
    print("Start it with: resume-matcher")


# --------------------------------------------------------------------------
# Start the app
# --------------------------------------------------------------------------

def tee_stream(stream, log_path: Path, echo: bool) -> None:
    with log_path.open("a", encoding="utf-8", errors="replace") as log:
        for line in iter(stream.readline, ""):
            log.write(line)
            log.flush()
            if echo:
                print(line, end="", flush=True)
    stream.close()


def start_app(root: Path, port: int, no_sync: bool, follow_logs: bool) -> int:
    backend = root / "apps" / "backend"
    frontend = root / "apps" / "frontend"

    if not backend.is_dir() or not frontend.is_dir():
        raise SystemExit(f"Repo not found at {root} (set RM_ROOT=/path/to/Resume-Matcher)")

    which_or_die("uv")
    env = node_env(root)
    if not no_sync:
        which_or_die("npm")

    changed = False if no_sync else sync_deps(root)
    if changed:
        clear_next_cache(root, port)

    node = which_or_die("node")
    next_bin = frontend / "node_modules" / "next" / "dist" / "bin" / "next"
    if not next_bin.is_file():
        raise SystemExit(
            f"Next.js is not installed at {next_bin}. Run: cd {frontend} && npm install"
        )

    if port_in_use(port):
        raise SystemExit(
            f"Port {port} is already in use. Stop the other server "
            "(or set FRONTEND_BASE_URL/--port to a free port)."
        )

    logs = log_dir()
    backend_log = logs / "resume-matcher-backend.log"
    frontend_log = logs / "resume-matcher-frontend.log"
    backend_log.write_text("", encoding="utf-8")
    frontend_log.write_text("", encoding="utf-8")

    creationflags = 0
    if os.name == "nt":
        creationflags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)

    print(f"Starting Resume Matcher — backend :8000, frontend :{port}")
    backend_proc = subprocess.Popen(
        ["uv", "run", "app"],
        cwd=str(backend),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
        creationflags=creationflags,
    )
    frontend_proc = subprocess.Popen(
        [node, str(next_bin), "dev", "-p", str(port)],
        cwd=str(frontend),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
        creationflags=creationflags,
    )

    threads = [
        threading.Thread(
            target=tee_stream,
            args=(backend_proc.stdout, backend_log, follow_logs),
            daemon=True,
        ),
        threading.Thread(
            target=tee_stream,
            args=(frontend_proc.stdout, frontend_log, follow_logs),
            daemon=True,
        ),
    ]
    for thread in threads:
        thread.start()

    print(f"backend  PID {backend_proc.pid}  → {backend_log}")
    print(f"frontend PID {frontend_proc.pid} → {frontend_log}")
    print(f"Open http://localhost:{port}  •  Ctrl+C stops both")

    stopping = False

    def stop(*_args) -> None:
        nonlocal stopping
        if stopping:
            return
        stopping = True
        for proc in (frontend_proc, backend_proc):
            if proc.poll() is None:
                proc.terminate()

    previous = {}
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            previous[sig] = signal.signal(sig, stop)
        except (ValueError, OSError):
            pass

    try:
        while True:
            backend_code = backend_proc.poll()
            frontend_code = frontend_proc.poll()
            if backend_code is not None or frontend_code is not None:
                stop()
                break
            time.sleep(0.4)

        for proc in (frontend_proc, backend_proc):
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)
        for thread in threads:
            thread.join(timeout=2)

    for proc in (frontend_proc, backend_proc):
        if proc.returncode not in (0, None):
            return proc.returncode
    return 0


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="resume-matcher",
        description="Start the Resume Matcher fork, update it from upstream, roll back, "
        "or configure the AI timeout.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""examples:
  resume-matcher                        start backend + frontend
  resume-matcher --timeout 20           allow AI calls to run up to 20 minutes, then start
  resume-matcher --update               pull upstream into this branch (creates a snapshot)
  resume-matcher --rollback             restore the newest snapshot
  resume-matcher --rollback 20261211    restore a snapshot by timestamp
  resume-matcher --backups              list snapshots
  resume-matcher --logs                 start and stream both logs to this terminal
""",
    )
    parser.add_argument("--update", action="store_true", help="fetch upstream and rebase/merge")
    parser.add_argument(
        "--rollback",
        nargs="?",
        const="latest",
        metavar="SNAPSHOT",
        help="restore a snapshot (default: newest)",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        metavar="MINUTES",
        help=f"set the AI timeout for backend and frontend ({MIN_TIMEOUT_MINUTES}-{MAX_TIMEOUT_MINUTES})",
    )
    parser.add_argument("--backups", action="store_true", help="list rollback snapshots")
    parser.add_argument("--yes", "-y", action="store_true", help="skip the rollback prompt")
    parser.add_argument("--logs", action="store_true", help="stream backend/frontend logs")
    parser.add_argument("--no-sync", action="store_true", help="skip dependency checks on start")
    parser.add_argument("--port", type=int, help="frontend port (default: FRONTEND_BASE_URL)")
    parser.add_argument("--root", help="repo path (default: this script's repo)")
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    root = repo_root(args.root)

    if not (root / "apps").is_dir():
        raise SystemExit(f"Not a Resume Matcher repo: {root}")

    actions = [bool(args.update), args.rollback is not None, args.backups]
    if sum(actions) > 1:
        parser.error("--update, --rollback and --backups are mutually exclusive")

    port = args.port if args.port is not None else frontend_port(root)

    if args.timeout is not None:
        set_timeout(root, args.timeout)

    if args.backups:
        cmd_backups(root)
        return 0
    if args.update:
        cmd_update(root, port)
        return 0
    if args.rollback is not None:
        cmd_rollback(root, args.rollback, args.yes, port)
        return 0

    return start_app(root, port, args.no_sync, args.logs)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
