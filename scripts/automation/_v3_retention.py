"""Retire only verified v3 objects after 24 newer publications have stopped using them."""
import json
from pathlib import Path
import re

if __package__:
    from . import _v3_transport as wire
else:
    import _v3_transport as wire

DATA = Path("webapps/quantum_exposure_v3/webapp_data")
MARKER = "published_generation.json"
GRACE = 24
OBJECT = re.compile(r"generations/objects/([a-f0-9]{2})/([a-f0-9]{64})(\.csv\.bin|\.rows\.bin|\.history\.bin|\.csv|\.txt|\.json)")


def canonical(name):
    match = OBJECT.fullmatch(name)
    return bool(match and match[2].startswith(match[1]))


def dependencies(manifest):
    required = set()
    for key, obj in manifest["artifacts"].items():
        required.add(wire.wire_path(key, obj))
        if obj.get("encoding") == "rows1":
            required.add(wire.checkpoint_path(obj["checkpoint"]))
    if not required or not all(map(canonical, required)):
        raise ValueError("Invalid v3 dependency")
    return required


def _buckets(parent, candidate):
    old = parent.get("retention", [])
    if (not isinstance(old, list) or len(old) > GRACE
            or any(not isinstance(group, list) or group != sorted(set(group))
                   or not all(map(canonical, group)) for group in old)):
        raise ValueError("Invalid retention buckets")
    prior = dependencies(parent)
    active = dependencies(candidate)
    # An object that returns to use restarts its grace period on retirement.
    buckets = [sorted(set(group) - active - prior) for group in old]
    return buckets, prior - active


def refresh(parent, candidate):
    """Replace the historical catalog without aging a checkpoint or removing files."""
    height = parent["snapshot_blockheight"]
    key = f"{height}/{wire.DETAIL}"
    if (height != candidate["snapshot_blockheight"]
            or parent["metadata"]["block_hash"] != candidate["metadata"]["block_hash"]
            or parent["artifacts"][key] != candidate["artifacts"][key]):
        raise ValueError("Unexpected tip change during catalog refresh")
    buckets, unused = _buckets(parent, candidate)
    if not buckets:
        buckets.append([])
    buckets[-1] = sorted(set(buckets[-1]) | unused)
    return buckets


def advance(parent, candidate):
    """Each bucket holds objects last needed by one previous generation."""
    if parent["snapshot_blockheight"] >= candidate["snapshot_blockheight"]:
        raise ValueError("Stale retention transition")
    buckets, unused = _buckets(parent, candidate)
    buckets.append(sorted(unused))
    expired = set()
    if len(buckets) > GRACE:
        expired = set(buckets.pop(0)).difference(*buckets)
    return buckets, expired


def bootstrap(earlier, parent):
    """Replay saved markers once to cover pre-policy releases without a directory sweep."""
    if 'retention' in parent or not 0 < len(earlier) < GRACE:
        raise ValueError("Invalid initial history")
    previous = earlier[0]
    if any("retention" in m for m in earlier):
        raise ValueError("Cannot reseed an existing policy")
    for current in [*earlier[1:], parent]:
        buckets, expired = advance(previous, current)
        if expired:
            raise ValueError("Bootstrap cannot delete data")
        previous = dict(current, retention=buckets)
    return previous


def verify_object(root, name):
    """A .csv.bin is named for its decoded bytes. Other names hash the stored bytes."""
    if not canonical(name):
        raise ValueError("Unexpected retention path")
    path = root / name
    if path.resolve() != path or not path.is_file() or path.stat().st_size > 12_000_000:
        raise ValueError("Unsafe retention object")
    payload = path.read_bytes()
    raw = wire.unpack(payload, wire.MAX_DETAIL) if name.endswith(".csv.bin") else payload
    if wire.digest(raw) != path.name.split(".")[0]:
        raise ValueError("Changed retention object")


def removals(repo, runs):
    """Use the installed parent's ledger. Never accept filenames to delete from a handoff."""
    markers = [r / "files" / DATA / MARKER for r in runs if (r / "files" / DATA / MARKER).is_file()]
    if len(markers) != 1:
        return set()
    root = repo.resolve() / DATA
    parent = json.loads((root / MARKER).read_bytes())
    child = json.loads(markers[0].read_bytes())
    if "retention" not in parent or "retention" not in child or child == parent:
        return set()
    expected, expired = advance(parent, child)
    if child["retention"] != expected or child.get("retention_parent") != parent["generation_id"]:
        raise ValueError("Retention parent changed")
    paths = set()
    for name in expired:
        if any((r / "files" / DATA / name).exists() for r in runs):
            raise ValueError("Retirement overlaps staged output")
        verify_object(root, name)
        paths.add((DATA / name).as_posix())
    return paths
