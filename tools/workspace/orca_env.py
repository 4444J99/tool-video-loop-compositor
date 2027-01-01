#!/usr/bin/env python3
"""Local per-workspace environment for Orca: ``create``, ``destroy`` and ``setup``.

``create`` clones the repository into a new instance directory and starts ``orca serve`` there with
its own Orca profile, bound to 127.0.0.1. ``destroy`` stops that server and removes the directory.
``setup`` prepares a checkout's ``.venv`` and checks the system tools. ``orca.yaml`` calls all three;
docs/governance/ORCA_WORKSPACE_ENV.md is the guide.

Only the standard library, and nothing newer than Python 3.9: the desktop app may start these with
the system interpreter and a minimal PATH. Standard output carries only the recipe result.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

CHECKOUT = Path(__file__).resolve().parents[2]
PROVIDER = "local-orca-serve"
# SIGHUP and SIGKILL do not exist on Windows; getattr keeps this module importable there while the
# signals still apply wherever the platform has them (the portability audit reads the AST, not getattr).
HANGUP = getattr(signal, "SIGHUP", signal.SIGTERM)
KILL = getattr(signal, "SIGKILL", signal.SIGTERM)
HANDLED_SIGNALS = tuple(dict.fromkeys((signal.SIGTERM, signal.SIGINT, HANGUP)))
RECORD = "instance.json"
KEY = re.compile(r"[0-9a-f]{12}")
SERVE_TIMEOUT = 180
STOP_TIMEOUT = 15
# Orca puts Unix sockets up to this far below its profile directory; macOS allows 104 bytes in all.
LONGEST_SOCKET = "/browser-sidecar-profile/daemon/daemon-v999.sock"
SOCKET_LIMIT = 103
MAC_CLI = "/Applications/Orca.app/Contents/Resources/bin/orca"
SUPPORTED_PYTHON = ("3.12", "3.13", "3.14")


class EnvironmentFailure(Exception):
    """A step failed for the stated reason."""


def log(message: str) -> None:
    print(f"[orca-env] {message}", file=sys.stderr, flush=True)


def state_root() -> Path:
    """Where instances live: SIMVLTANEA_ENV_ROOT, else beside Orca's own workspaces in ~/orca."""
    configured = os.environ.get("SIMVLTANEA_ENV_ROOT")
    if not configured:
        return Path.home() / "orca" / "env"
    root = Path(configured)
    if not root.is_absolute() or root == Path(root.anchor) or root == Path.home():
        raise EnvironmentFailure("SIMVLTANEA_ENV_ROOT must be an absolute directory of its own")
    return root


def instance_key(instance_id: str) -> str:
    """A short, path-safe name that ``destroy`` can derive again from the instance id alone."""
    if not instance_id:
        raise EnvironmentFailure("no Orca VM instance id (ORCA_VM_INSTANCE_ID)")
    return hashlib.sha256(instance_id.encode()).hexdigest()[:12]


def profile_directory(instance: Path) -> Path:
    return instance / "p"


def processes() -> dict[int, tuple[int, str]]:
    """Every process as pid -> (parent pid, command line)."""
    listing = subprocess.run(["ps", "-axww", "-o", "pid=,ppid=,command="], check=True,
                             stdout=subprocess.PIPE, encoding="utf-8", errors="replace").stdout
    table = {}
    for line in listing.splitlines():
        fields = line.split(None, 2)
        if len(fields) == 3:
            table[int(fields[0])] = (int(fields[1]), fields[2])
    return table


def owned_processes(profile: Path, table: dict[int, tuple[int, str]], own_pid: int) -> set[int]:
    """The processes that name this instance's private Orca profile, and all their descendants."""
    names = {f"{profile}/", f"{Path(os.path.realpath(profile))}/"}
    owned = {pid for pid, (_, command) in table.items() if any(name in command for name in names)}
    grew = True
    while grew:
        children = {pid for pid, (parent, _) in table.items() if parent in owned} - owned
        owned |= children
        grew = bool(children)
    ancestors, pid = set(), own_pid
    while pid in table and pid not in ancestors:
        ancestors.add(pid)
        pid = table[pid][0]
    return owned - ancestors


def stop_processes(profile: Path) -> None:
    deadline = time.monotonic() + STOP_TIMEOUT
    known: dict[int, str] = {}
    while True:
        table = processes()
        # A child can outlive its parent, so keep following each one seen; the command line has to
        # match as well, in case its pid is reused.
        remaining = owned_processes(profile, table, os.getpid()) | {
            pid for pid, command in known.items() if pid in table and table[pid][1] == command}
        if not remaining:
            return
        force = time.monotonic() > deadline
        if time.monotonic() > deadline + STOP_TIMEOUT:
            raise EnvironmentFailure(f"processes did not stop: {sorted(remaining)}")
        for pid in remaining if force else remaining - known.keys():
            try:
                os.kill(pid, KILL if force else signal.SIGTERM)
            except ProcessLookupError:
                pass
        known.update((pid, table[pid][1]) for pid in remaining)
        time.sleep(0.25)


def remove_instance(root: Path, key: str) -> bool:
    """Stop and delete one instance; False when it is already gone."""
    if not KEY.fullmatch(key):
        raise EnvironmentFailure("the resource id is not one of this recipe's")
    instance = root / key
    if instance.is_symlink():
        raise EnvironmentFailure(f"{instance} is a symbolic link; refusing to remove it")
    stop_processes(profile_directory(instance))
    if not instance.exists():
        return False
    if not (instance / RECORD).is_file():
        raise EnvironmentFailure(f"{instance} has no {RECORD}; refusing to remove it")
    # The record goes last, so an interrupted removal can be run again.
    for entry in sorted(instance.iterdir(), key=lambda path: path.name == RECORD):
        if entry.is_dir() and not entry.is_symlink():
            shutil.rmtree(entry)
        else:
            entry.unlink()
    instance.rmdir()
    return True


def git(*arguments: str, cwd: Path) -> str:
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    result = subprocess.run(["git", *arguments], cwd=str(cwd), env=env, stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, encoding="utf-8")
    if result.returncode:
        raise EnvironmentFailure(f"git {arguments[0]} failed with exit code {result.returncode}")
    return result.stdout.strip()


def clone(target: Path) -> None:
    url = (os.environ.get("SIMVLTANEA_ENV_REPO_URL") or os.environ.get("ORCA_REPO_URL")
           or git("remote", "get-url", "origin", cwd=CHECKOUT))
    ref = os.environ.get("SIMVLTANEA_ENV_REF") or "main"
    log(f"cloning {ref}")
    # Objects come from this checkout where possible, then are copied so the clone stands alone.
    git("clone", "--quiet", "--reference-if-able", str(CHECKOUT), "--dissociate", "--branch", ref,
        "--", url, str(target), cwd=CHECKOUT)


def orca_cli() -> str:
    for candidate in (os.environ.get("ORCA_CLI_COMMAND"), shutil.which("orca"), MAC_CLI):
        if candidate and Path(candidate).is_absolute() and os.access(candidate, os.X_OK):
            return candidate
    raise EnvironmentFailure("the orca command was not found; install its CLI from Orca's settings")


def server_environment(profile: Path) -> dict[str, str]:
    """This environment without the calling Orca session's or agent's identity."""
    env = {name: value for name, value in os.environ.items()
           if not name.startswith(("ORCA_", "CLAUDE_CODE_")) and name != "CLAUDECODE"}
    # orcad is Orca's Node server: the Electron one needs a login session with a display.
    env.update(ORCA_USER_DATA_PATH=str(profile), ORCA_SERVE_RUNTIME="orcad")
    return env


def write_profile(instance: Path) -> Path:
    profile = profile_directory(instance)
    if len(os.fsencode(str(profile) + LONGEST_SOCKET)) > SOCKET_LIMIT:
        raise EnvironmentFailure(f"{instance} is too long a path for Orca's sockets; "
                                 "set SIMVLTANEA_ENV_ROOT to a shorter directory")
    profile.mkdir(mode=0o700)
    settings = {
        "workspaceDir": str(instance / "worktrees"),  # so that destroy removes the worktrees too
        "agentStatusHooksEnabled": False,  # hooks are installed in the user's shared agent settings
    }
    (profile / "orca-data.json").write_text(json.dumps({"settings": settings}), encoding="utf-8")
    return profile


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def private_file(path: Path) -> int:
    return os.open(str(path), os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600)


def serve(instance: Path, repository: Path) -> dict:
    """Start the server, detached, and return the recipe result it prints."""
    cli, profile, port = orca_cli(), write_profile(instance), free_port()
    output, errors = instance / "serve.json", instance / "serve.log"
    log(f"starting orca serve on 127.0.0.1:{port}")
    out, err = private_file(output), private_file(errors)
    try:
        child = subprocess.Popen(
            [cli, "serve", "--port", str(port), "--bind", "127.0.0.1", "--refuse-public",
             "--pairing-address", f"ws://127.0.0.1:{port}", "--project-root", str(repository),
             "--recipe-json"],
            cwd=str(repository), env=server_environment(profile), stdin=subprocess.DEVNULL,
            stdout=out, stderr=err, start_new_session=True)
    finally:
        os.close(out)
        os.close(err)
    deadline = time.monotonic() + SERVE_TIMEOUT
    while time.monotonic() < deadline:
        try:
            result = json.loads(output.read_text(encoding="utf-8"))
        except ValueError:
            result = None
        if isinstance(result, dict) and result.get("pairingCode"):
            output.unlink()  # it holds the pairing code; the server keeps its open handle
            return result
        if child.poll() not in (None, 0):  # the launcher may hand over to the server and exit 0
            break
        time.sleep(0.25)
    tail = errors.read_text(encoding="utf-8", errors="replace")[-2000:]
    raise EnvironmentFailure(f"orca serve gave no recipe result; the end of its log:\n{tail}")


def interrupted(number: int, _frame: object) -> None:
    raise EnvironmentFailure(f"stopped by signal {number}")


def create() -> int:
    instance_id = os.environ.get("ORCA_VM_INSTANCE_ID", "")
    key, root = instance_key(instance_id), state_root()
    instance = root / key
    for number in HANDLED_SIGNALS:
        signal.signal(number, interrupted)
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if instance.exists() and remove_instance(root, key):
        log("removed an earlier attempt at this instance")
    instance.mkdir(mode=0o700)
    try:
        (instance / RECORD).write_text(json.dumps({"instanceId": instance_id}), encoding="utf-8")
        repository = instance / "repo"
        clone(repository)
        result = serve(instance, repository)
        result["userData"] = {"provider": PROVIDER, "resourceId": key, "root": str(root)}
        print(json.dumps(result), flush=True)
    except BaseException:
        for number in HANDLED_SIGNALS:
            signal.signal(number, signal.SIG_IGN)
        log("create failed; removing the instance")
        remove_instance(root, key)
        raise
    log(f"instance {key} is ready")
    return 0


def destroy(payload_text: str) -> int:
    try:
        payload = json.loads(payload_text) if payload_text.strip() else {}
    except ValueError as error:
        raise EnvironmentFailure("the lifecycle payload is not JSON") from error
    user_data = (payload.get("recipeResult") or {}).get("userData") or {}
    root = state_root()
    if user_data.get("root", str(root)) != str(root):
        raise EnvironmentFailure(f"this instance was created under {user_data['root']}; "
                                 "set SIMVLTANEA_ENV_ROOT to that directory and try again")
    key = user_data.get("resourceId") or instance_key(
        payload.get("instanceId") or os.environ.get("ORCA_VM_INSTANCE_ID", ""))
    removed = remove_instance(root, key)
    log(f"instance {key} " + ("removed" if removed else "was already gone"))
    return 0


def run(command: list[str]) -> None:
    log(" ".join(command))
    if subprocess.run(command, cwd=str(CHECKOUT), stdin=subprocess.DEVNULL).returncode:
        raise EnvironmentFailure(f"{Path(command[0]).name} failed")


def supported(python: Path) -> bool:
    try:
        version = subprocess.run([str(python), "-c", "import sys; print('%d.%d' % sys.version_info[:2])"],
                                 stdout=subprocess.PIPE, encoding="utf-8").stdout.strip()
    except OSError:
        return False
    return version in SUPPORTED_PYTHON


def setup() -> int:
    """Install the pinned verification dependencies in .venv; safe to run again."""
    missing = [tool for tool in ("ffmpeg", "ffprobe") if not shutil.which(tool)]
    if missing:
        raise EnvironmentFailure(f"{' and '.join(missing)} not found; install FFmpeg "
                                 "(macOS: brew install ffmpeg; Debian: apt-get install ffmpeg)")
    venv, uv = CHECKOUT / ".venv", shutil.which("uv")
    python = venv / "bin" / "python"
    if not supported(python):
        if uv:
            run([uv, "venv", "--clear", "--python", SUPPORTED_PYTHON[0], str(venv)])
        else:
            found = [path for path in map(shutil.which, (f"python{v}" for v in SUPPORTED_PYTHON)) if path]
            if not found:
                raise EnvironmentFailure("install uv, or Python " + ", ".join(SUPPORTED_PYTHON))
            run([found[0], "-m", "venv", "--clear", str(venv)])
    requirements = ["-c", "constraints/verification.txt", "-e", ".[verification]"]
    if uv:
        run([uv, "pip", "install", "--python", str(python), *requirements])
    else:
        run([str(python), "-m", "pip", "install", *requirements])
    # The browser tests use an installed Chrome or Chromium and never download one.
    run([str(python), "-c", "from simvltanea.browser.browser_executable import browser_executable; "
                            "print('browser:', browser_executable())"])
    log("setup complete; activate it with: source .venv/bin/activate")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("step", choices=("create", "destroy", "setup"))
    step = parser.parse_args().step
    try:
        if step == "create":
            return create()
        if step == "destroy":
            return destroy(sys.stdin.read())
        return setup()
    except (EnvironmentFailure, OSError, subprocess.SubprocessError) as error:
        log(f"{step} failed: {error}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
