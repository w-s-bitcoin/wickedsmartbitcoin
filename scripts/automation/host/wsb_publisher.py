"""Install beside pipeline_recovery.py, outside every editable website checkout."""
from contextlib import contextmanager
import fcntl
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parent
STATE = ROOT / ".wsb-recovery"
SITE = ROOT.parent / "repos" / "wickedsmartbitcoin-production"
ORIGIN = "https://github.com/w-s-bitcoin/wickedsmartbitcoin.git"
GIT = ["git", "-c", "credential.helper=", "-c", "credential.helper=!/opt/homebrew/bin/gh auth git-credential"]


class Busy(Exception):
    pass


def git(repo, *args):
    return subprocess.check_output([*GIT, *args], cwd=repo, stderr=subprocess.DEVNULL,
                                   env={**os.environ, "GIT_TERMINAL_PROMPT": "0"}, timeout=120).strip()


def current(repo):
    if repo.is_symlink() or not (repo / ".git").is_dir() or (repo / ".git").is_symlink():
        return False
    try:
        # Do not load a runner from a private branch or an unpushed local commit.
        return (git(repo, "branch", "--show-current") == b"main"
                and git(repo, "remote", "get-url", "origin") == ORIGIN.encode()
                and git(repo, "remote", "get-url", "--push", "origin") == ORIGIN.encode()
                and git(repo, "rev-parse", "HEAD") == git(repo, "rev-parse", "origin/main")
                and not git(repo, "status", "--porcelain", "--untracked-files=all"))
    except subprocess.CalledProcessError:
        return False


def prepare():
    if current(SITE):
        return
    if SITE.is_symlink() or (SITE.exists() and not (SITE / ".git").is_dir()):
        raise RuntimeError("Unexpected production path, manual review required")
    if (SITE / ".git/index.lock").exists() or (SITE / ".git/worktrees").exists():
        raise Busy("Production has an index lock or linked worktrees")
    # Use the same filesystem. Even if interrupted between renames, the next
    # pass can recreate the missing checkout. Never delete an old clone.
    archive = Path(tempfile.mkdtemp(prefix="wsb-recovery-", dir=SITE.parent))
    replacement = archive / "fresh"
    git(SITE.parent, "clone", "--no-local", "--single-branch", "--branch", "main",
        "--depth=3", ORIGIN, str(replacement))
    if not current(replacement):
        raise RuntimeError("Replacement failed production preflight")
    if SITE.exists():
        if (SITE / ".git/index.lock").exists() or (SITE / ".git/worktrees").exists():
            raise Busy("Production has an index lock or linked worktrees")
        SITE.rename(archive / "preserved")
    try:
        replacement.rename(SITE)
    except OSError:
        if not SITE.exists() and (archive / "preserved").exists():
            (archive / "preserved").rename(SITE)
        raise
    with (STATE / "checkout-recovery.log").open("a") as log:
        print(int(time.time()), archive, file=log)
    print("Production checkout recovered. Recovery directory:", archive, flush=True)


def live_lock(path):
    try:
        pid = int(path.read_text().splitlines()[0])
        if pid <= 0:
            return True
        os.kill(pid, 0)
        return True
    except (FileNotFoundError, ProcessLookupError):
        return False
    except (PermissionError, ValueError, IndexError):
        return True


@contextmanager
def checkout(timeout=180):
    # Covers preflight through final deploy. The deployer keeps its existing
    # lock and push lease. Never hold the ingestion lock from the hourly job.
    STATE.mkdir(mode=0o700, exist_ok=True)
    deadline = time.monotonic() + timeout
    with (STATE / "checkout.lock").open("a+") as lock:
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise Busy("Production checkout in use")
                time.sleep(1)
        if any(live_lock(Path("/tmp") / f"animations_{job}.lock")
               for job in ("git_deploy", "onchain", "1h", "1d")):
            raise Busy("Existing production process active")
        prepare()
        yield lock.fileno()


def environment():
    return {**os.environ, "ANIMATIONS_REPO_DIR": str(SITE),
            "ANIMATIONS_DEV_REPO_DIR": str(SITE.parent / "wickedsmartbitcoin-dev"),
            "ANIMATIONS_DEV_DATA_SYNC_SCRIPT": str(SITE / "scripts/sync_main_data_to_dev.py"),
            "PYTHONDONTWRITEBYTECODE": "1", "WSB_PUBLISHER_ROOT": str(SITE)}


def launch(source):
    if source not in ("1h", "onchain"):
        raise ValueError("Unknown publisher")
    with checkout() as fd:
        if (ROOT / ".storage-maintenance").exists():
            return 1
        runner = SITE / "scripts/automation" / f"_run_{source}.py"
        return subprocess.run([sys.executable, str(runner)], env=environment(),
                              pass_fds=(fd,)).returncode


if __name__ == "__main__":
    if ROOT.name != "onchain" or len(sys.argv) != 2:
        raise SystemExit("Use the installed onchain launcher with 1h or onchain")
    os.umask(0o077)
    raise SystemExit(launch(sys.argv[1]))
