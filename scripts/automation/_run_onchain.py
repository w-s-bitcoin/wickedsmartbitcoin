#!/usr/bin/env python3

import os
import hashlib
import subprocess
import sys
import time
import json
import math
import shutil
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv

LOCK_PATH = Path("/tmp/animations_onchain.lock")
LOCK_1D = Path("/tmp/animations_1d.lock")
ONCHAIN_PENDING = Path("/tmp/animations_onchain_pending")
STAGING_ROOT = Path("/tmp/animations_deploy_staging")
STAGING_SOURCE = "onchain"
GIT_FETCH_TIMEOUT_SECONDS = 45
GIT_SSH_CONNECT_TIMEOUT_SECONDS = 10
AUTOMATION_DIR = Path(__file__).resolve().parent
if str(AUTOMATION_DIR) not in sys.path:
    sys.path.insert(0, str(AUTOMATION_DIR))
if str(AUTOMATION_DIR.parent) not in sys.path:
    sys.path.insert(0, str(AUTOMATION_DIR.parent))
from _git_sync_guard import can_stage_across_rewritten_data_tip, merge_rewritten_data_tip, resume_interrupted_commit
import _git_deploy as deployment
from _v3_pilot import stage_pilot
from _bch import stage_bch, stage_offchain

DEFAULT_MAIN_DIR = Path("/Users/wicked/Projects/animations")
DEFAULT_ENV_PATH = DEFAULT_MAIN_DIR / ".env"
ENV_PATH = Path(os.getenv("ANIMATIONS_ENV_FILE", str(DEFAULT_ENV_PATH))).expanduser()
load_dotenv(dotenv_path=ENV_PATH)

MAIN_DIR = Path(os.getenv("MAIN_DIR", str(DEFAULT_MAIN_DIR))).expanduser()
GIT_DEPLOY_SCRIPT = AUTOMATION_DIR / "_git_deploy.py"
REPO_DIR = Path(os.getenv("ANIMATIONS_REPO_DIR", str(AUTOMATION_DIR.parents[1]))).expanduser()

CASASCIUS_WEBAPP_DIR = REPO_DIR / "webapps" / "casascius_explorer"
CASASCIUS_WORKSPACE_REQUIRED_FILES = (
    "scripts/casascius_explorer_webapp_data_update.py",
    "scripts/generate_right_panel_data.py",
    "casascius_explorer.js",
    "assets/casascius_data_manifest.js",
    "data/casascius_explorer.csv",
)
CASASCIUS_WORKSPACE_OPTIONAL_FILES = (
    "data/casascius_graded.csv",
    "data/casascius_explorer_update_state.json",
)
CASASCIUS_DEPLOY_FILES = [
    CASASCIUS_WEBAPP_DIR / "data" / "casascius_explorer.csv",
    CASASCIUS_WEBAPP_DIR / "data" / "casascius_explorer_update_state.json",
    CASASCIUS_WEBAPP_DIR / "assets" / "right_panel_data.js",
]

BIP110_SCRIPT = REPO_DIR / "webapps" / "bip110_signaling" / "bip110_webapp_data_update.py"
ISSUANCE_RATE_SCRIPT = REPO_DIR / "webapps" / "issuance_rate" / "issuance_rate_webapp_data_update.py"
ASSETS_DIR = REPO_DIR / "assets"
TOP_KPIS_JSON = ASSETS_DIR / "top_kpis.json"
PATOSHI_RECENT_SPENDS_JSON = REPO_DIR / "webapps" / "patoshi_pattern" / "webapp_data" / "patoshi_recent_spends.json"
BIP110_WEBAPP_DATA_DIR = REPO_DIR / "webapps" / "bip110_signaling" / "webapp_data"
ISSUANCE_RATE_WEBAPP_DATA_DIR = REPO_DIR / "webapps" / "issuance_rate" / "webapp_data"
TARGET_SUPPLY_CAP_SATS = 2_099_999_997_690_000
MAX_TARGET_HEX = "00000000FFFF0000000000000000000000000000000000000000000000000000"
MAX_TARGET_INT = int(MAX_TARGET_HEX, 16)
TARGET_BLOCK_INTERVAL_SECONDS = 600
DIFFICULTY_INTERVAL = 2016
BIP110_FINAL_UPDATE_HEIGHT = 967_679


def now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def fmt_duration(seconds: float) -> str:
    s = int(round(seconds))
    m, s = divmod(s, 60)
    h, m = divmod(m, 60)
    if h:
        return f"{h}h {m}m {s}s"
    if m:
        return f"{m}m {s}s"
    return f"{s}s"


# These overrides apply only to Git commands launched by production automation.
# Manual Git keeps the maintainer's YubiKey SSH authentication and signing.
AUTOMATION_GIT_CONFIG = (
    "-c", "url.https://github.com/.insteadOf=git@github.com:",
    "-c", "credential.helper=",
    "-c", "credential.helper=!/opt/homebrew/bin/gh auth git-credential",
    "-c", "commit.gpgsign=false",
)


def automation_git_command(cmd):
    return ["git", *AUTOMATION_GIT_CONFIG, *cmd[1:]] if cmd and cmd[0] == "git" else cmd


def run(cmd, cwd=None, timeout=None):
    env = os.environ.copy()
    env.setdefault("GIT_TERMINAL_PROMPT", "0")
    env.setdefault(
        "GIT_SSH_COMMAND",
        f"ssh -o BatchMode=yes -o ConnectTimeout={GIT_SSH_CONNECT_TIMEOUT_SECONDS}",
    )
    return subprocess.run(
        automation_git_command(cmd),
        cwd=cwd,
        check=True,
        text=True,
        capture_output=True,
        timeout=timeout,
        env=env,
    )


def run_soft(cmd, cwd=None):
    return subprocess.run(automation_git_command(cmd), cwd=cwd, check=False, text=True, capture_output=True, env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})


def create_stage_run_dir() -> Path:
    STAGING_ROOT.mkdir(parents=True, exist_ok=True)
    run_id = f"{STAGING_SOURCE}-{datetime.now().strftime('%Y%m%d%H%M%S')}-{os.getpid()}"
    run_dir = STAGING_ROOT / run_id
    run_dir.mkdir(parents=True, exist_ok=False)
    return run_dir


def stage_file(run_dir: Path, source_file: Path, repo_dest_file: Path) -> bool:
    if not source_file.exists():
        return False
    rel_path = repo_dest_file.relative_to(REPO_DIR)
    staged_dest = run_dir / "preparing" / rel_path
    staged_dest.parent.mkdir(parents=True, exist_ok=True)
    temp = run_dir / "copying"
    shutil.copy2(source_file, temp)
    temp.replace(staged_dest)
    return True


def stage_tree(run_dir: Path, source_dir: Path, repo_dest_dir: Path) -> int:
    if not source_dir.exists():
        return 0
    count = 0
    for src in source_dir.rglob("*"):
        if not src.is_file():
            continue
        rel = src.relative_to(source_dir)
        if stage_file(run_dir, src, repo_dest_dir / rel):
            count += 1
    return count


def acquire_lock() -> None:
    if not deployment.acquire_lock(LOCK_PATH):
        raise SystemExit(1)


def release_lock() -> None:
    deployment.release_lock(LOCK_PATH)


def mark_onchain_pending() -> None:
    ONCHAIN_PENDING.write_text(f"{os.getpid()}\n{datetime.now(timezone.utc).isoformat()}\n")


def is_lock_active(path: Path) -> bool:
    """Return True only if the lock file exists AND the recorded PID is still running."""
    if not path.exists():
        return False
    try:
        pid = int(path.read_text().strip())
        os.kill(pid, 0)
        return True
    except (ValueError, ProcessLookupError):
        return False
    except PermissionError:
        return True  # process exists, owned by another user


def git_pull_rebase(repo_dir: Path) -> bool:
    try:
        res = run(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=str(repo_dir))
        branch = res.stdout.strip() or "main"
        if branch != "main":
            return False
        run(["git", "fetch", "origin"], cwd=str(repo_dir), timeout=GIT_FETCH_TIMEOUT_SECONDS)

        counts = run(["git", "rev-list", "--left-right", "--count", f"origin/{branch}...HEAD"], cwd=str(repo_dir))
        behind_str, ahead_str = counts.stdout.strip().split()
        behind = int(behind_str)
        ahead = int(ahead_str)

        if ahead == 0 and behind == 0:
            print(f"[Onchain] Repo already matches origin/{branch}")
            return True

        if ahead == 0:
            run(["git", "merge", "--ff-only", f"origin/{branch}"], cwd=str(repo_dir))
            print(f"[Onchain] Fast-forwarded to origin/{branch}")
            return True

        if resume_interrupted_commit(repo_dir, branch):
            print("Resuming journaled data publication.")
            return True

        if can_stage_across_rewritten_data_tip(repo_dir, branch, ahead, behind):
            if merge_rewritten_data_tip(repo_dir):
                print("[Onchain] Merged rewritten automation tip; retained the validated local data generation.")
                return True
            print("[Onchain] Could not merge rewritten automation tip; skipping data update.")
            return False

        local_only = run(
            ["git", "log", "--format=%s", f"origin/{branch}..HEAD"],
            cwd=str(repo_dir),
        )
        local_subjects = [line.strip() for line in local_only.stdout.splitlines() if line.strip()]
        preview = ", ".join(local_subjects[:3])
        if len(local_subjects) > 3:
            preview += ", ..."

        print(
            f"[Onchain] Skipping git sync: {branch} has {ahead} local-only commit(s); "
            "rebasing automation onto a working branch is unsafe."
        )
        if behind:
            print(f"[Onchain] origin/{branch} is also ahead by {behind} commit(s).")
        if preview:
            print(f"[Onchain] Local-only commits: {preview}")
        return False
    except subprocess.TimeoutExpired:
        print(
            f"[Onchain] Timed out running git fetch origin after {GIT_FETCH_TIMEOUT_SECONDS}s; skipping this update."
        )
        return False
    except subprocess.CalledProcessError as e:
        print(f"[Onchain] Failed to sync from origin before running; skipping this update. | {e.stderr.strip()}")
        return False


def run_script(script_path: Path, env: dict[str, str] | None = None) -> bool:
    if not script_path.exists():
        print(f"[Onchain] Skipped: {script_path.name}")
        return False

    t0 = time.perf_counter()
    try:
        subprocess.run([sys.executable, str(script_path)], check=True, env=env, cwd=str(script_path.parent))
        elapsed = fmt_duration(time.perf_counter() - t0)
        print(f"[Onchain] Executed {script_path.name} | Time: {elapsed}")
        return True
    except Exception as e:
        elapsed = fmt_duration(time.perf_counter() - t0)
        print(f"[Onchain] Error: {script_path.name} | Time: {elapsed} | {e}")
        return False


def calc_epoch(height: int) -> int:
    return (height // 210000) + 1


def calc_epoch_complete(height: int) -> float:
    # Floor to 3 decimals so values never round up across thresholds.
    progress_in_epoch = height % 210000
    return (progress_in_epoch * 1000 // 210000) / 1000


def calc_subsidy_btc(height: int) -> float:
    return calc_subsidy_sats(height) / 100_000_000


def calc_subsidy_sats(height: int) -> int:
    halvings = height // 210000
    if halvings >= 64:
        return 0
    return 5_000_000_000 >> halvings


def calc_target_hashrate_hps(target_hex: str | None) -> float | None:
    cleaned_target = str(target_hex or "").strip().lower().removeprefix("0x")
    if not cleaned_target:
        return None

    try:
        target_int = int(cleaned_target, 16)
    except ValueError:
        return None

    if target_int <= 0:
        return None

    difficulty_from_target = MAX_TARGET_INT / target_int
    return difficulty_from_target * (2 ** 32) / TARGET_BLOCK_INTERVAL_SECONDS


def format_difficulty_display(difficulty: float | None) -> str:
    if not isinstance(difficulty, (int, float)) or difficulty <= 0:
        return "n/a"

    scales = [
        (1e18, "Q"),  # quintillions
        (1e15, "q"),  # quadrillions
        (1e12, "T"),  # trillions
        (1e9, "B"),   # billions
    ]
    for threshold, suffix in scales:
        if difficulty >= threshold:
            return f"{difficulty / threshold:.2f}{suffix}"

    return f"{difficulty:.2f}"


def load_current_kpi_block() -> tuple[int, int, str, float, int, int] | None:
    """Read one consistent snapshot of the latest fully ingested chain."""
    try:
        import psycopg2

        connection = psycopg2.connect(
            host=os.getenv("POSTGRES_HOST"),
            database=os.getenv("POSTGRES_DB", "bitcoin_data"),
            user=os.getenv("POSTGRES_USER"),
            password=os.getenv("POSTGRES_PASSWORD"),
            connect_timeout=10,
            options="-c default_transaction_read_only=on",
        )
        try:
            with connection.cursor() as cursor:
                cursor.execute("""
                    WITH totals AS (
                        SELECT MAX(blockheight) AS height,
                               COUNT(*) AS blocks,
                               COUNT(blocksubsidy) AS supply_rows,
                               SUM(blocksubsidy) AS issued_sats
                        FROM blockheader
                    )
                    SELECT tip.blockheight, tip.time, tip.bits, tip.difficulty,
                           totals.blocks, totals.supply_rows, totals.issued_sats,
                           epoch_start.time
                    FROM totals
                    JOIN blockheader AS tip ON tip.blockheight = totals.height
                    JOIN blockheader AS epoch_start
                      ON epoch_start.blockheight = totals.height - MOD(totals.height, %s)
                """, (DIFFICULTY_INTERVAL,))
                row = cursor.fetchone()
        finally:
            connection.close()
    except Exception as exc:
        print(f"[Onchain] Could not read current KPI block: {exc}")
        return None

    if not row:
        print("[Onchain] No ingested block available for top KPIs")
        return None
    try:
        height, block_time, bits, difficulty, block_count, supply_rows, issued_sats, epoch_start_time = row
        height = int(height)
        block_time = int(block_time)
        difficulty = float(difficulty)
        issued_sats = int(issued_sats)
        epoch_start_time = int(epoch_start_time)
        if (height < 0 or block_time <= 0 or int(block_count) != height + 1
                or int(supply_rows) != int(block_count)
                or not math.isfinite(difficulty) or difficulty <= 0
                or issued_sats < 0 or epoch_start_time <= 0):
            raise ValueError("incomplete or invalid ingested chain")
        bits = str(bits).strip().lower().removeprefix("0x")
        if len(bits) != 8:
            raise ValueError("invalid compact target")
        int(bits, 16)
        return height, block_time, bits, difficulty, issued_sats, epoch_start_time
    except (TypeError, ValueError) as exc:
        print(f"[Onchain] Skipping invalid KPI block: {exc}")
        return None


def target_hex_from_bits(bits: str) -> str:
    compact = int(bits, 16)
    exponent = compact >> 24
    mantissa = compact & 0x007fffff
    if compact & 0x00800000 or mantissa == 0:
        raise ValueError("invalid compact target")
    target = (mantissa >> (8 * (3 - exponent))) if exponent <= 3 else (mantissa << (8 * (exponent - 3)))
    if target <= 0 or target > MAX_TARGET_INT:
        raise ValueError("compact target outside Bitcoin proof-of-work range")
    return f"{target:064x}"


def issued_subsidy_sats_through(height: int) -> int:
    completed_epochs, blocks_in_epoch = divmod(height + 1, 210_000)
    full = sum(210_000 * calc_subsidy_sats(epoch * 210_000) for epoch in range(completed_epochs))
    return full + blocks_in_epoch * calc_subsidy_sats(completed_epochs * 210_000)


def projected_difficulty_adjustment_percent(height: int, block_time: int, epoch_start_time: int) -> float | None:
    intervals_mined = height % DIFFICULTY_INTERVAL
    elapsed_seconds = block_time - epoch_start_time
    if intervals_mined == 0 or elapsed_seconds <= 0:
        return None
    target_timespan = DIFFICULTY_INTERVAL * TARGET_BLOCK_INTERVAL_SECONDS
    # The retarget compares the first and last timestamps in a 2,016-block
    # period, so the observed pace spans 2,015 intervals when it is complete.
    projected_timespan = elapsed_seconds * (DIFFICULTY_INTERVAL - 1) / intervals_mined
    bounded_timespan = min(max(projected_timespan, target_timespan / 4), target_timespan * 4)
    return round((target_timespan / bounded_timespan - 1) * 100, 2)


def build_top_kpis_payload() -> dict | None:
    snapshot = load_current_kpi_block()
    if snapshot is None:
        return None
    block_height, block_timestamp, bits, difficulty, supply_sats, epoch_start_timestamp = snapshot
    try:
        target_hex = target_hex_from_bits(bits)
    except ValueError as exc:
        print(f"[Onchain] Skipping invalid KPI target: {exc}")
        return None
    target_hashrate_hps = calc_target_hashrate_hps(target_hex)
    block_time_utc = datetime.fromtimestamp(block_timestamp, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    subsidy_sats = calc_subsidy_sats(block_height)
    issued_subsidy_sats = issued_subsidy_sats_through(block_height)
    return {
        "block_height": block_height,
        "block_time_utc": block_time_utc,
        "epoch": calc_epoch(block_height),
        "epoch_complete": calc_epoch_complete(block_height),
        "subsidy_btc": calc_subsidy_btc(block_height),
        "subsidy_sats": subsidy_sats,
        "supply_btc": round(supply_sats / 100_000_000, 8),
        "supply_target_complete": issued_subsidy_sats / TARGET_SUPPLY_CAP_SATS,
        "target_hex": target_hex,
        "target_hashrate_hps": target_hashrate_hps,
        "difficulty": difficulty,
        "difficulty_display": format_difficulty_display(difficulty),
        "difficulty_epoch_start_timestamp": epoch_start_timestamp,
        "projected_difficulty_adjustment_percent": projected_difficulty_adjustment_percent(
            block_height, block_timestamp, epoch_start_timestamp
        ),
    }


def target_anchor(assets: Path) -> tuple[int, str]:
    """Use a stable overlap behind the latest hourly row, even at a shard change."""
    import csv
    from build_target_hashes import BLOCK_FILENAME

    paths = sorted((int(m[1]), p) for p in assets.glob("block_data_*.csv")
                   if (m := BLOCK_FILENAME.fullmatch(p.name)))
    recent = []
    for _, path in reversed(paths):
        # Shards have up to 100,000 rows. Only read the last 64 KiB.
        with path.open("rb") as f:
            fields = f.readline().decode().strip().split(",")
            if f.seek(0, 2) > 65536:
                f.seek(-65536, 2)
                f.readline()
            else:
                f.seek(0)
                f.readline()
            rows = list(csv.DictReader((line.decode() for line in f), fieldnames=fields))
        for row in reversed(rows):
            recent.append((int(row["block_height"]), row["block_hash"]))
            if len(recent) == 145:
                return recent[-1]
    if not recent or recent[-1][0] != 0:
        raise ValueError("Missing hourly block history")
    return recent[-1]


def stage_target_hashes(run_dir: Path, height: int) -> str:
    import psycopg2
    from build_target_hashes import tail_rows

    anchor, block_hash = target_anchor(ASSETS_DIR)
    connection = psycopg2.connect(
        host=os.getenv("POSTGRES_HOST"), port=os.getenv("POSTGRES_PORT") or 5432,
        database=os.getenv("POSTGRES_DB", "bitcoin_data"), user=os.getenv("POSTGRES_USER"),
        password=os.getenv("POSTGRES_PASSWORD"), connect_timeout=5,
        options="-c default_transaction_read_only=on -c statement_timeout=60000 -c lock_timeout=3000",
    )
    try:
        with connection.cursor() as cursor:
            cursor.execute("""
                SELECT blockheight, time, blockhash, previousblockhash, difficulty
                FROM public.blockheader WHERE blockheight > %s AND blockheight <= %s
                ORDER BY blockheight
            """, (anchor, height))
            rows = [[int(h), int(ts), digest, parent, float(difficulty)]
                    for h, ts, digest, parent, difficulty in cursor]
    finally:
        connection.close()
    if not rows:
        raise ValueError("Missing Target blocks")
    tail = dict(anchor_height=anchor, anchor_hash=block_hash, tip_height=height,
                tip_hash=rows[-1][2], blocks=rows)
    for _ in tail_rows(tail):
        pass
    output = run_dir / "target_hashes_tail.json"
    output.write_text(json.dumps(tail, separators=(",", ":")) + "\n")
    if not stage_file(run_dir, output, ASSETS_DIR / output.name):
        raise RuntimeError("Target staging failed")
    print(f"[Onchain] Target & Block Hashes linked {anchor + 1}-{height}")
    return tail["tip_hash"]


def prepare_casascius_workspace(source_dir: Path, workspace_dir: Path) -> None:
    """Copy the updater's inputs without the app's large static image library."""
    if workspace_dir.exists():
        shutil.rmtree(workspace_dir)
    for relative_path in CASASCIUS_WORKSPACE_REQUIRED_FILES + CASASCIUS_WORKSPACE_OPTIONAL_FILES:
        source = source_dir / relative_path
        if relative_path in CASASCIUS_WORKSPACE_OPTIONAL_FILES and not source.exists():
            continue
        destination = workspace_dir / relative_path
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)


def phase_casascius_data(run_dir: Path, height: int, block_hash: str) -> bool:
    print("[Onchain] Checking Casascius Explorer")
    if not CASASCIUS_WEBAPP_DIR.exists():
        print(f"⏭️ Skipped missing Casascius webapp dir: {CASASCIUS_WEBAPP_DIR}")
        return False

    workspace_dir = run_dir / "tmp_webapps" / "casascius_explorer_workspace"
    prepare_casascius_workspace(CASASCIUS_WEBAPP_DIR, workspace_dir)

    script = workspace_dir / "scripts" / "casascius_explorer_webapp_data_update.py"
    script_env = os.environ.copy()
    script_env["CASASCIUS_EXPLORER_ENV_FILE"] = str(ENV_PATH)
    script_env["CASASCIUS_EXPECTED_TIP"] = f"{height}:{block_hash}"
    ran = run_script(script, env=script_env)
    if not ran:
        print("🗂️ Casascius job skipped: updater failed")
        return False

    state = json.loads((workspace_dir / "data/casascius_explorer_update_state.json").read_text())
    if (state.get("last_checked_height") != height or state.get("last_checked_hash") != block_hash
            or state.get("missing_stxo_archive_tables")):
        raise ValueError("Incomplete Casascius checkpoint")
    tracker = workspace_dir / "data/casascius_explorer.csv"
    panel = (workspace_dir / "assets/right_panel_data.js").read_text()
    data = json.loads(panel.removeprefix("window.CASASCIUS_RIGHT_PANEL_DATA = ").strip().removesuffix(";"))
    fingerprint = hashlib.sha256(tracker.read_bytes()).hexdigest()
    if data["publication"]["tracker"]["sha256"] != fingerprint or state.get("tracker_sha256") != fingerprint:
        raise ValueError("Casascius tracker and panel disagree")
    # Include the whole generation even on an unchanged balance. This also
    # supersedes every file from a retained, interrupted previous stage.
    for dest in CASASCIUS_DEPLOY_FILES:
        if not stage_file(run_dir, workspace_dir / dest.relative_to(CASASCIUS_WEBAPP_DIR), dest):
            return False
    print(f"[Onchain] Casascius checked through {height}")
    return True


def stage_top_kpis_json(run_dir: Path, payload: dict) -> bool:
    try:
        temp_output = run_dir / "generated" / "top_kpis.json"
        temp_output.parent.mkdir(parents=True, exist_ok=True)
        temp_output.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        stage_file(run_dir, temp_output, TOP_KPIS_JSON)
        print(f"[Onchain] Staged top KPIs for deploy: {TOP_KPIS_JSON}")
        return True
    except Exception as e:
        print(f"[Onchain] Failed staging top KPIs JSON: {e}")
        return False


def stage_patoshi(run_dir: Path, height: int, block_hash: str) -> bool:
    """Stage both Patoshi feeds together before exposing the publication marker."""
    import psycopg2
    if str(REPO_DIR) not in sys.path:
        sys.path.insert(0, str(REPO_DIR))
    from webapps.patoshi_pattern import patoshi_webapp_data_update as producer

    output = run_dir / "generated" / "patoshi"
    source = PATOSHI_RECENT_SPENDS_JSON.parent
    connection = psycopg2.connect(
        host=os.getenv("POSTGRES_HOST"), port=os.getenv("POSTGRES_PORT") or 5432,
        database=os.getenv("POSTGRES_DB", "bitcoin_data"),
        user=os.getenv("POSTGRES_USER"), password=os.getenv("POSTGRES_PASSWORD"),
        connect_timeout=5, options="-c statement_timeout=60000 -c lock_timeout=3000",
    )
    try:
        connection.set_session(isolation_level="REPEATABLE READ", readonly=True)
        with connection.cursor() as cursor:
            meta = producer.publish_snapshot(cursor, source, output, height, block_hash,
                                             datetime.now(timezone.utc))
    finally:
        connection.close()

    csv_name = "patoshi_blocks.csv"
    csv_file = output / csv_name
    current = source / csv_name
    candidate = csv_file if csv_file.is_file() else current
    if (meta["spending_height_last_queried_height"] != height
            or meta["spending_height_last_queried_hash"] != block_hash
            or meta["spent_without_spending_date_count"] or meta["spent_without_spending_height_count"]
            or meta["data_sha256"] != hashlib.sha256(candidate.read_bytes()).hexdigest()):
        raise ValueError("Incomplete Patoshi generation")
    # An older retained stage may otherwise install a different CSV beneath
    # our metadata when publication resumes after a failed push.
    relative = current.relative_to(REPO_DIR)
    retained = any((d / "files" / relative).is_file() for d in STAGING_ROOT.glob("onchain-*"))
    changed = csv_file.is_file() and (not current.is_file() or
                                     hashlib.sha256(current.read_bytes()).hexdigest() != meta["data_sha256"])
    if (changed or retained) and not stage_file(run_dir, candidate, current):
        return False
    print(f"[Onchain] Patoshi {height} {meta['spending_height_query_status']}, CSV changed={changed}")
    return all(stage_file(run_dir, output / name, source / name)
               for name in ("patoshi_recent_spends.json", "patoshi_metadata.json"))


def bip110_dashboard_finalized(data_dir: Path = BIP110_WEBAPP_DATA_DIR) -> bool:
    metadata_path = data_dir / "bip110_metadata.json"
    if not metadata_path.exists():
        return False
    try:
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        source_height = int(metadata.get("source_block_height"))
    except Exception as e:
        print(f"[Onchain] Could not inspect BIP110 finalization state: {e}")
        return False
    return source_height >= BIP110_FINAL_UPDATE_HEIGHT


def trigger_git_deploy_if_safe(*, allow_active_onchain_lock: bool = False) -> bool:
    if not GIT_DEPLOY_SCRIPT.exists():
        print("[Onchain] Missing deploy script.")
        return False

    onchain_lock_blocks_deploy = is_lock_active(LOCK_PATH) and not allow_active_onchain_lock
    if is_lock_active(LOCK_1D) or onchain_lock_blocks_deploy:
        print("[Onchain] Skipping deploy: lock active.")
        return False

    print("[Onchain] Triggering deploy.")
    deploy_env = os.environ.copy()
    deploy_env["ANIMATIONS_DEPLOY_SOURCE"] = STAGING_SOURCE
    return subprocess.run([sys.executable, str(GIT_DEPLOY_SCRIPT)], check=False, cwd=str(GIT_DEPLOY_SCRIPT.parent), env=deploy_env).returncode == 0


def main() -> int:
    acquire_lock()
    try:
        mark_onchain_pending()
        print(f"[Onchain] Start {now_str()}")
        if not git_pull_rebase(REPO_DIR):
            print("[Onchain] Skipping data update: repo could not be synced cleanly from origin.")
            return 1
        run_dir = create_stage_run_dir()
        print(f"[Onchain] Staging run dir: {run_dir}")

        # The watchdog can reconcile a stationary tip without republishing
        # unrelated charts. Both paths share Git preflight and the same lock.
        reconciliation = os.getenv("WSB_PATOSHI_ONLY")
        if reconciliation:
            height_text, block_hash = reconciliation.split(":")
            if not stage_patoshi(run_dir, int(height_text), block_hash):
                return 1
            (run_dir / "preparing").replace(run_dir / "files")
            return 0 if trigger_git_deploy_if_safe(allow_active_onchain_lock=True) else 1

        staged_bip110_data_dir = run_dir / "tmp_bip110_webapp_data"
        if bip110_dashboard_finalized():
            ran = False
            print(f"[Onchain] BIP110 finalized at height {BIP110_FINAL_UPDATE_HEIGHT:,}; skipping update.")
        else:
            if BIP110_WEBAPP_DATA_DIR.exists():
                shutil.copytree(BIP110_WEBAPP_DATA_DIR, staged_bip110_data_dir, dirs_exist_ok=True)
                print(f"[Onchain] Seeded BIP110 staged data from existing cache: {BIP110_WEBAPP_DATA_DIR}")
            script_env = os.environ.copy()
            script_env["BIP110_WEBAPP_DATA_DIR"] = str(staged_bip110_data_dir)
            ran = run_script(BIP110_SCRIPT, env=script_env)
            status = "updated" if ran else "skipped"
            print(f"[Onchain] BIP110 {status}")

        staged_count = 0
        if ran:
            staged_count += stage_tree(run_dir, staged_bip110_data_dir, BIP110_WEBAPP_DATA_DIR)
            print(f"[Onchain] Staged BIP110 data files: {staged_count}")

        # Top KPIs follow the ingested chain even after BIP-110 analysis ends.
        payload = build_top_kpis_payload()
        kpis_ok = bool(payload) and stage_top_kpis_json(run_dir, payload)
        print(f"[Onchain] Top KPIs {'staged' if kpis_ok else 'skipped'}")

        if not kpis_ok:
            return 1
        height = payload["block_height"]
        block_hash = stage_target_hashes(run_dir, height)
        if not stage_patoshi(run_dir, height, block_hash):
            return 1
        (run_dir / "preparing").replace(run_dir / "files")
        print("[Onchain] Deploying current-block data before slower issuance outputs.")
        if not trigger_git_deploy_if_safe(allow_active_onchain_lock=True):
            return 1

        staged_issuance_rate_data_dir = run_dir / "tmp_issuance_rate_webapp_data"
        # The producer writes all three issuance artifacts from the database.
        # Copying the previous 11 MB payload here only adds disk work per block.
        issuance_env = os.environ.copy()
        issuance_env["ISSUANCE_RATE_WEBAPP_DATA_DIR"] = str(staged_issuance_rate_data_dir)
        issuance_ran = run_script(ISSUANCE_RATE_SCRIPT, env=issuance_env)
        issuance_status = "updated" if issuance_ran else "skipped"
        print(f"[Onchain] Issuance rate {issuance_status}")
        if not issuance_ran:
            return 1
        issuance_staged_count = stage_tree(run_dir, staged_issuance_rate_data_dir, ISSUANCE_RATE_WEBAPP_DATA_DIR)
        print(f"[Onchain] Staged issuance rate data files: {issuance_staged_count}")
        if issuance_staged_count != 3 or not phase_casascius_data(run_dir, height, block_hash):
            return 1
        stage_pilot(REPO_DIR, run_dir, height, block_hash)
        stage_bch(REPO_DIR, run_dir, height, block_hash)
        stage_offchain(REPO_DIR, run_dir, height, block_hash)
        (run_dir / "preparing").replace(run_dir / "files")
        if not trigger_git_deploy_if_safe(allow_active_onchain_lock=True):
            return 1
        print("[Onchain] Done.")
    finally:
        release_lock()

    return 0


if __name__ == "__main__":
    deployment.require_installed_checkout(REPO_DIR)
    raise SystemExit(main())
