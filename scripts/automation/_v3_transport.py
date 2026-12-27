"""Immutable transport for the pilot. One checkpoint and at most one independent patch."""
import base64
import gzip
import hashlib
import io
from pathlib import Path
import re
import struct

DETAIL = "dashboard_pubkeys_ge_1btc.csv"
HISTORY = "historical_eco.csv"
INTERVAL = 24
HISTORY_STEP = 10_000
GRID_ROWS = 160
MAX_DETAIL = 48_000_000
MAX_HISTORY = 4_000_000
MAX_PATCH = 5_000_000


def history_heights(latest):
    """Ascending milestones and one tip, including when the tip itself is a milestone."""
    if type(latest) is not int or latest <= 0:
        raise ValueError("Invalid history boundary")
    return [*range(HISTORY_STEP, latest, HISTORY_STEP), latest]


def digest(data):
    return hashlib.sha256(data).hexdigest()


def object_path(sha, suffix):
    if not re.fullmatch("[0-9a-f]{64}", sha):
        raise ValueError("Invalid object digest")
    return f"generations/objects/{sha[:2]}/{sha}{suffix}"


def unpack(data, limit):
    with gzip.GzipFile(fileobj=io.BytesIO(data)) as stream:
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("Uncompressed data exceeds limit")
    return raw


def checked(data, spec):
    if len(data) != spec["bytes"] or digest(data) != spec["sha256"]:
        raise ValueError("Unexpected object size or digest")
    return data


def make_patch(base, current):
    """Encode contiguous runs of unchanged CSV lines and literal replacement bytes."""
    rows = base.splitlines(keepends=True)
    index = {row: i for i, row in enumerate(rows)}
    out = bytearray(b"rows1")
    for data in (base, current):
        out.extend(hashlib.sha256(data).digest())
    start = count = 0
    literal = bytearray()
    for line in current.splitlines(keepends=True):
        pos = index.get(line)
        if count and pos != start + count:
            out.extend(struct.pack(">cII", b"c", start, count))
            count = 0
        if pos is None:
            literal.extend(line)
        else:
            if literal:
                out.extend(struct.pack(">cI", b"l", len(literal)))
                out.extend(literal)
                literal.clear()
            if not count:
                start = pos
            count += 1
    if count:
        out.extend(struct.pack(">cII", b"c", start, count))
    if literal:
        out.extend(struct.pack(">cI", b"l", len(literal)))
        out.extend(literal)
    return bytes(out)


def apply_patch(base, patch, spec):
    if (len(patch) < 69 or patch[:5] != b"rows1"
            or patch[5:37].hex() != digest(base) or patch[37:69].hex() != spec["sha256"]
            or not 0 < spec["bytes"] <= MAX_DETAIL):
        raise ValueError("Wrong patch boundary")
    offsets = [0]
    for line in base.splitlines(keepends=True):
        offsets.append(offsets[-1] + len(line))
    buf = bytearray()
    i = 69
    while i < len(patch):
        if i + 5 > len(patch):
            raise ValueError("Short operation")
        kind, pos = struct.unpack_from(">cI", patch, i)
        i += 5
        if kind == b"c" and i + 4 <= len(patch):
            count, = struct.unpack_from(">I", patch, i)
            i += 4
            if count == 0 or pos + count >= len(offsets):
                raise ValueError("Invalid copy range")
            source, start, end = base, offsets[pos], offsets[pos + count]
        elif kind == b"l" and pos and i + pos <= len(patch):
            source, start, end = patch, i, i + pos
            i += pos
        else:
            raise ValueError("Invalid patch operation")
        if len(buf) + end - start > spec["bytes"]:
            raise ValueError("Patch overflow")
        buf.extend(source[start:end])
    return checked(bytes(buf), spec)


def anchor(manifest):
    h = manifest["snapshot_blockheight"]
    detail = manifest["artifacts"][f"{h}/{DETAIL}"]
    if detail.get("encoding") == "rows1":
        return detail["checkpoint"]
    return dict(height=h, sha256=detail["sha256"], bytes=detail["bytes"])


def checkpoint_path(spec):
    if type(spec["height"]) is not int or spec["height"] < 1 or not 0 < spec["bytes"] <= MAX_DETAIL:
        raise ValueError("Invalid checkpoint")
    return object_path(spec["sha256"], ".csv.bin")


def wire_path(key, obj):
    codec = obj.get("encoding")
    if codec == "rows1" and key.endswith("/" + DETAIL):
        path = object_path(obj["wire_sha256"], ".rows.bin")
    elif codec == "gzip" and key == HISTORY:
        path = object_path(obj["wire_sha256"], ".history.bin")
    elif codec is None:
        path = object_path(obj["sha256"], Path(key).suffix)
    else:
        raise ValueError("Unexpected object encoding")
    if path != obj["path"]:
        raise ValueError("Noncanonical path")
    return path + (".bin" if codec is None and key.endswith("/" + DETAIL) and obj["bytes"] > 24_000_000 else "")


def decode(key, obj, payload, load):
    path = wire_path(key, obj)
    codec = obj.get("encoding")
    if codec and digest(payload) != obj["wire_sha256"]:
        raise ValueError("Incorrect wire bytes")
    if codec == "rows1":
        spec = obj["checkpoint"]
        if not 0 < int(key.split("/")[0]) - spec["height"] < INTERVAL:
            raise ValueError("Checkpoint out of range")
        base = checked(unpack(load(checkpoint_path(spec)), MAX_DETAIL), spec)
        return apply_patch(base, unpack(payload, MAX_PATCH), obj)
    if codec == "gzip":
        payload = unpack(payload, MAX_HISTORY)
        if "latest_grid" in obj:
            tail = base64.b64decode(obj["latest_grid"], validate=True)
            payload += unpack(tail, min(MAX_HISTORY - len(payload), 64_000))
    elif path.endswith(".csv.bin"):
        payload = unpack(payload, MAX_DETAIL)
    return checked(payload, obj)


def encode(key, obj, raw, previous, load, *, force_full=False):
    """Convert a verified raw artifact to an immutable public object and descriptor."""
    checked(raw, obj)
    spec = dict(obj)
    payload = raw
    if key == HISTORY:
        # The immutable prefix is identical between milestones. Only the final
        # grid travels inside the marker. Verify the hash of the complete CSV.
        prefix = raw
        if obj.get("first_snapshot") == HISTORY_STEP:
            parts = raw.splitlines(keepends=True)
            heights = history_heights(obj["latest_snapshot"])
            if (len(parts) != 1 + GRID_ROWS * len(heights)
                    or any(row.partition(b",")[0] != str(heights[i // GRID_ROWS]).encode()
                           for i, row in enumerate(parts[1:]))):
                raise ValueError("Incomplete milestone series")
            prefix = b"".join(parts[:-GRID_ROWS])
            tail = gzip.compress(b"".join(parts[-GRID_ROWS:]), compresslevel=4, mtime=0)
            spec["latest_grid"] = base64.b64encode(tail).decode("ascii")
        payload = gzip.compress(prefix, compresslevel=4, mtime=0)
        spec.update(encoding="gzip", wire_sha256=digest(payload))
        spec["path"] = object_path(spec["wire_sha256"], ".history.bin")
    elif key.endswith("/" + DETAIL) and len(raw) > 24_000_000:
        base = anchor(previous) if previous else None
        height = int(key.split("/")[0])
        if base and not force_full and 0 < height - base["height"] < INTERVAL:
            prior = checked(unpack(load(checkpoint_path(base)), MAX_DETAIL), base)
            delta = make_patch(prior, raw)
            if len(delta) <= MAX_PATCH:
                payload = gzip.compress(delta, compresslevel=4, mtime=0)
                spec.update(encoding="rows1", checkpoint=base, wire_sha256=digest(payload))
                spec["path"] = object_path(spec["wire_sha256"], ".rows.bin")
        if "encoding" not in spec:
            payload = gzip.compress(raw, compresslevel=4, mtime=0)
    if decode(key, spec, payload, load) != raw:
        raise ValueError("Wire round trip failed")
    return spec, payload
