"""Optional, bounded handoff of an already verified public v3 export to phase two."""
import csv
import hashlib
import io
import json
import os
from pathlib import Path
import re
import tempfile
import time

if __package__:
    from . import _v3_transport as wire, _v3_retention as retention
else:
    import _v3_transport as wire, _v3_retention as retention

DATA = Path("webapps/quantum_exposure_v3/webapp_data")
MARKER = "published_generation.json"
CATALOG = {"latest_snapshot.txt", "identity_groups.json", "snapshots_index.csv",
           "archived_index.csv", "historical_eco.csv", "historical_archived.csv"}
SUMMARY = {"analysis_versions.json", "dashboard_snapshot_meta.csv",
           "dashboard_pubkeys_aggregates.csv", "dashboard_script_corrections.csv",
           "dashboard_pubkeys_ge_1btc_top100.csv"}
DETAIL = wire.DETAIL
MARKER_LIMIT = 512_000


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
    cycle = win.get("mode") == "checkpoint-cycle"
    if cycle and win["last"] != win["base"] + wire.INTERVAL:
        return False
    return (win["start"] <= time.time() < win["end"] <= win["start"] + (28800 if cycle else 7200)
            and win["base"] < height <= win["last"] <= win["base"] + (wire.INTERVAL if cycle else 6))


def _bundle(folder, receipt, height, block_hash, installed, parent):
    raw = _read(folder, MARKER, MARKER_LIMIT)
    if hashlib.sha256(raw).hexdigest() != receipt["marker"]:
        raise ValueError("Pilot marker changed")
    manifest = json.loads(raw)
    meta = manifest["metadata"]
    if (manifest["format"] != 2 or manifest["snapshot_blockheight"] != height
            or meta["block_hash"] != block_hash or meta["label_version"] != "chain-behavior-v1"
            or not re.fullmatch(f"v3-{height}-{block_hash[-16:]}-[0-9a-f]{{12}}", manifest["generation_id"])):
        raise ValueError("Wrong pilot generation")
    if "retention" in manifest or "retention" in parent:
        if "history" not in receipt or manifest.get("retention_parent") != parent["generation_id"]:
            raise ValueError("Missing pilot parent")
        if receipt.get("bootstrap"):
            earlier = json.loads(_read(folder, "prior_markers.json", 1_000_000))
            parent = retention.bootstrap(earlier, parent)
            for group in parent["retention"]:
                for name in group:
                    retention.verify_object(installed, name)
        expected, expired = retention.advance(parent, manifest)
        for name in expired:
            retention.verify_object(installed, name)
        if manifest.get("retention") != expected:
            raise ValueError("Incorrect retention history")
    objects = manifest["artifacts"]
    detail = f"{height}/{DETAIL}"
    names = CATALOG | {detail} | {f"{height}/{key}" for key in SUMMARY}
    earlier = receipt.get("history", [] if receipt["previous"] is None else [receipt["previous"]])
    milestones = "history_step" in parent or "history_step" in manifest
    if (not isinstance(earlier, list) or (not milestones and len(earlier) > 144)
            or any(type(n) is not int or not 0 < n < height for n in earlier)
            or earlier != sorted(set(earlier))):
        raise ValueError("Invalid history heights")
    if milestones:
        if (manifest.get("history_step") != wire.HISTORY_STEP
                or "history" not in receipt
                or earlier != wire.history_heights(height)[:-1]):
            raise ValueError("Missing or unexpected historical milestone")
    for historical in earlier:
        names.update(f"{historical}/{key}" for key in SUMMARY)
    if set(objects) != names or objects[detail]["rows"] != receipt["rows"] or receipt["rows"] < 1:
        raise ValueError("Incomplete pilot generation")
    if objects[detail].get("encoding") == "rows1" and objects[detail]["checkpoint"] != wire.anchor(parent):
        raise ValueError("Unrelated checkpoint")
    for key, obj in objects.items():
        path = wire.wire_path(key, obj)
        payload = _read(folder, path, 12_000_000 if key == detail else 1_000_000)
        content = wire.decode(key, obj, payload, lambda rel: _read(installed, rel, 12_000_000))
        if "history" in receipt:
            heights = receipt["history"] + [height]
            if key == "snapshots_index.csv":
                index = csv.DictReader(io.StringIO(content.decode()))
                if [int(r["snapshot_blockheight"]) for r in index] != heights[::-1]:
                    raise ValueError("Incomplete index")
            if key == wire.HISTORY:
                rows = csv.DictReader(io.StringIO(content.decode()))
                if [int(r["snapshot"]) for r in rows] != [n for n in heights for _ in range(wire.GRID_ROWS)]:
                    raise ValueError("Incomplete historical grid")
            if milestones and key in ("archived_index.csv", "historical_archived.csv"):
                if list(csv.DictReader(io.StringIO(content.decode()))):
                    raise ValueError("Unexpected additional history")
            if "/" in key and int(key.split("/")[0]) != height and _read(installed, path, 1_000_000) != payload:
                raise ValueError("Unverified historical object")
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
        receipt = json.loads(_read(folder, "ready.json", 4096))
        current = _read(repo / DATA, MARKER, MARKER_LIMIT)
        window = json.loads(_read(root, "window.json", 1024))
        if window.get("mode") == "checkpoint-cycle":
            child = json.loads(_read(folder, MARKER, MARKER_LIMIT))
            if "retention" not in child or wire.anchor(child)["height"] != window["base"] + 1:
                return False
        if (receipt["parent"] != hashlib.sha256(current).hexdigest()
                or json.loads(current)["snapshot_blockheight"] >= height):
            return False
        # Build off to the side so a rejected handoff cannot leak partial files.
        with tempfile.TemporaryDirectory(dir=run_dir) as tmp:
            candidate = Path(tmp) / "payload"
            for path, payload in _bundle(folder, receipt, height, block_hash, repo / DATA, json.loads(current)):
                existing = repo / DATA / path
                if path != MARKER and existing.exists():
                    if existing.read_bytes() != payload:
                        raise ValueError("Immutable pilot object changed")
                    continue
                dest = candidate / path
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(payload)
            if (not _enabled(root, height) or json.loads(_read(root, "window.json", 1024)) != window
                    or (repo / DATA / MARKER).read_bytes() != current):
                return False
            target = run_dir / "preparing" / DATA
            target.parent.mkdir(parents=True, exist_ok=True)
            candidate.rename(target)
    except Exception as exc:
        print(f"[Onchain] Skipping optional v3 snapshot at {height} ({type(exc).__name__}).")
        return False
    print(f"[Onchain] Staged v3 snapshot at {height}.")
    return True
