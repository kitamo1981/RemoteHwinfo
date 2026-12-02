"""Find and install fast-forward updates from the repository's main branch."""
import os
from pathlib import Path
import subprocess
import sys


NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
REMOTE_MAIN = "refs/remotes/origin/main"


def git(root, *args, check=True, timeout=10):
    return subprocess.run(
        ["git", "-C", str(root), *args], check=check, timeout=timeout,
        capture_output=True, encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL,
        creationflags=NO_WINDOW, env=dict(os.environ, GIT_TERMINAL_PROMPT="0"),
    )


def available_update(root):
    if not (root / ".git").exists():
        return None
    try:
        if git(root, "branch", "--show-current").stdout.strip() != "main":
            return None
        git(root, "fetch", "--no-tags", "origin", f"refs/heads/main:{REMOTE_MAIN}", timeout=25)
        head = git(root, "rev-parse", "HEAD").stdout.strip()
        target = git(root, "rev-parse", REMOTE_MAIN).stdout.strip()
        if head != target and git(root, "merge-base", "--is-ancestor", head, target, check=False).returncode == 0:
            return target
    except (OSError, subprocess.SubprocessError):
        pass
    return None


def install_update(root, target):
    if git(root, "branch", "--show-current").stdout.strip() != "main":
        raise RuntimeError("Przełącz repozytorium na gałąź main.")
    if git(root, "status", "--porcelain", "--untracked-files=no").stdout:
        raise RuntimeError("Najpierw zapisz lub odłóż lokalne zmiany w repozytorium.")

    git(root, "merge", "--ff-only", "--no-overwrite-ignore", target, timeout=60)
    subprocess.run(
        [str(Path(sys.executable).with_name("python.exe")), "-X", "utf8", str(root / "instalacja.py")],
        cwd=root, check=True, timeout=180, creationflags=NO_WINDOW,
        stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8", errors="replace",
    )


def launch_command(config, bind, hidden):
    executable = str(Path(sys.executable).with_name("pythonw.exe"))
    script = str(Path(__file__).with_name("windows_tray.py").resolve())
    command = [executable, "-X", "utf8", script]
    if config is not None:
        command.extend(["--config", str(config.resolve())])
    if bind is not None:
        command.extend(["--bind", str(bind)])
    if hidden:
        command.append("--start-hidden")
    return command
