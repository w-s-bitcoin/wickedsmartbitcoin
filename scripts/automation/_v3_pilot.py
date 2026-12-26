"""Optional, bounded handoff of an already verified public v3 export to phase two."""
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import re
import tempfile
import time

DATA = Path("webapps/quantum_exposure_v3/webapp_data")
MARKER = "published_generation.json"
CATALOG = {"latest_snapshot.txt", "identity_groups.json", "snapshots_index.csv",
           "archived_index.csv", "historical_eco.csv", "historical_archived.csv"}
SUMMARY = {"analysis_versions.json", "dashboard_snapshot_meta.csv",
           "dashboard_pubkeys_aggregates.csv", "dashboard_script_corrections.csv",
           "dashboard_pubkeys_ge_1btc_top100.csv"}
DETAIL = "dashboard_pubkeys_ge_1btc.csv"


def _read(root, name, limit):
    path = root / name
    if path.resolve() != path or not path.is_file() or path.stat().st_size > limit:
        raise ValueError("Invalid pilot file")
    return path.read_bytes()


def _enabled(root, height):
    if not (root / "window.json").exists():
        return False
    stat = root.stat()
    if stat.st_uid != os.getuid() or stat.st_mode & 0o077:
        raise ValueError("Expected an owner-only pilot directory")
    win = json.loads(_read(root, "window.json", 1024))
    return (win["start"] <= time.time() < win["end"] <= win["start"] + 7200
            and win["base"] < height <= win["last"] <= win["base"] + 6)


def _bundle(folder, receipt, height, block_hash):
    raw = _read(folder, MARKER, 65536)
    if hashlib.sha256(raw).hexdigest() != receipt["marker"]:
        raise ValueError("Pilot marker changed")
    manifest = json.loads(raw)
    meta = manifest["metadata"]
    if (manifest["format"] != 2 or manifest["snapshot_blockheight"] != height
            or meta["block_hash"] != block_hash or meta["label_version"] != "chain-behavior-v1"
            or not re.fullmatch(f"v3-{height}-{block_hash[-16:]}-[0-9a-f]{{12}}", manifest["generation_id"])):
        raise ValueError("Wrong pilot generation")
    objects = manifest["artifacts"]
    detail = f"{height}/{DETAIL}"
    names = CATALOG | {detail} | {f"{height}/{key}" for key in SUMMARY}
    earlier = receipt["previous"]
    if earlier is not None:
        if type(earlier) is not int or not 0 < earlier < height:
            raise ValueError("Invalid previous height")
        names.update(f"{earlier}/{key}" for key in SUMMARY)
    if set(objects) != names or objects[detail]["rows"] != receipt["rows"] or receipt["rows"] < 1:
        raise ValueError("Incomplete pilot generation")
    for key, obj in objects.items():
        digest = obj["sha256"]
        if not re.fullmatch("[0-9a-f]{64}", digest):
            raise ValueError("Bad pilot digest")
        path = f"generations/objects/{digest[:2]}/{digest}{Path(key).suffix}"
        if obj["path"] != path:
            raise ValueError("Noncanonical pilot path")
        compressed = key == detail and obj["bytes"] > 24_000_000
        path += ".bin" if compressed else ""
        payload = _read(folder, path, 12_000_000 if compressed else 1_000_000)
        content = payload
        if compressed:
            if obj["bytes"] > 48_000_000:
                raise ValueError("Oversized pilot detail")
            with gzip.GzipFile(fileobj=io.BytesIO(payload)) as stream:
                content = stream.read(obj["bytes"] + 1)
        if len(content) != obj["bytes"] or hashlib.sha256(content).hexdigest() != digest:
            raise ValueError("Corrupt pilot object")
        if key == "latest_snapshot.txt" and content != f"{height}\n".encode():
            raise ValueError("Wrong pilot tip")
        if key == "identity_groups.json" and json.loads(content) != {"groups": {}, "group_descriptions": {}}:
            raise ValueError("Unexpected attribution")
        yield path, payload
    yield MARKER, raw


def stage_pilot(repo, run_dir, height, block_hash):
    """No wait, no extra deploy. Ignore missing, stale or incomplete handoffs."""
    root = repo.parent.parent / "onchain/quantum-v3/per-block"
    try:
        if not _enabled(root, height) or not re.fullmatch("[0-9a-f]{64}", block_hash):
            return False
        folder = root / block_hash
        if not (folder / "ready.json").exists():
            return False
        receipt = json.loads(_read(folder, "ready.json", 1024))
        current = _read(repo / DATA, MARKER, 65536)
        if (receipt["parent"] != hashlib.sha256(current).hexdigest()
                or json.loads(current)["snapshot_blockheight"] >= height):
            return False
        # Build off to the side so a rejected handoff cannot leak partial files.
        with tempfile.TemporaryDirectory(dir=run_dir) as tmp:
            candidate = Path(tmp) / "payload"
            for path, payload in _bundle(folder, receipt, height, block_hash):
                existing = repo / DATA / path
                if path != MARKER and existing.exists():
                    if existing.read_bytes() != payload:
                        raise ValueError("Immutable pilot object changed")
                    continue
                dest = candidate / path
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(payload)
            if not _enabled(root, height) or (repo / DATA / MARKER).read_bytes() != current:
                return False
            target = run_dir / "preparing" / DATA
            target.parent.mkdir(parents=True, exist_ok=True)
            candidate.rename(target)
    except Exception as exc:
        print(f"[Onchain] Skipping optional v3 snapshot at {height} ({type(exc).__name__}).")
        return False
    print(f"[Onchain] Staged v3 snapshot at {height}.")
    return True
