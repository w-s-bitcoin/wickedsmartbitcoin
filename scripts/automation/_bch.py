"""Optional aggregate-only BCH and reserve disclosures for the second onchain publication."""
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import tempfile

DEST = Path("assets/quantum_bch.json")
OFFCHAIN_DEST = Path("assets/quantum_offchain.json")
PRESETS = [0, 1, 10, 100, 1000]
SLIDER = sorted({0, *(i * t for t in PRESETS[1:] for i in range(1, 11))})
LIMIT = 2_000_000


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def compact(obj):
    return json.dumps(obj, separators=(",", ":"), allow_nan=False).encode("ascii")


def encode(rows, *, offchain=False):
    return compact({"version": 2 if offchain else 1, "rows": rows,
                    "sha256": hashlib.sha256(compact(rows)).hexdigest()}) + b"\n"


def decode(raw, *, offchain=False):
    require(len(raw) <= LIMIT, "oversize supplement")
    rows = json.loads(raw)["rows"]
    require(encode(rows, offchain=offchain) == raw and isinstance(rows, list) and rows, "bad supplement digest or format")
    prev = prior_count = prior_cutoff = 0
    start = 700000 if offchain else 480000
    for h, block, supply, exposed, stamp, cut, anchor, when, grid in rows:
        require(all(type(x) is int for x in (h, supply, exposed, stamp, cut, when))
                and start <= h and prev < h
                and 0 < exposed <= supply <= 2100000000000000, "bad snapshot")
        if offchain:
            # Number of admitted proof packages, latest eligible height and UTC cutoff.
            require(type(anchor) is int and 0 < cut < 2**31 and cut >= prior_count
                    and 695636 <= anchor <= h and anchor >= prior_cutoff
                    and 1628899200 <= when <= stamp + 7200 and when % 86400 == 0,
                    "invalid evidence cutoff")
            prior_count, prior_cutoff = cut, anchor
        else:
            require(478559 <= cut and 1501500000 < when <= stamp
                    and re.fullmatch(r"0{8}[a-f0-9]{56}", anchor), "bad BCH cutoff")
        require(re.fullmatch(r"0{8}[a-f0-9]{56}", block), "bad block hash")
        require([level[0] for level in grid] in (PRESETS, SLIDER), "bad thresholds")
        last = None
        for level in grid:
            require(len(level) == 13 and all(type(x) is int and 0 <= x < 2**53 for x in level),
                    "invalid aggregate")
            require(level[1]+level[5] == level[9] <= supply-exposed and level[2]+level[6] == level[10]
                    and max(level[3], level[7]) <= level[11] <= level[3]+level[7], "invalid union")
            if offchain:
                require(all(level[i]+level[i+4] == level[i+8] for i in (3,4)), "overlapping policies")
            for i in (1, 5, 9):
                sats, outputs, groups, weight = level[i:i+4]
                require(groups <= outputs and bool(weight) == bool(outputs), "invalid group count or weight")
                if offchain:
                    require(bool(groups) == bool(outputs) and (not sats or outputs), "unfunded group")
            require(last is None or all(x <= y for x, y in zip(level[1:], last[1:])), "unordered totals")
            last = level
        prev = h
    require([r[0] for r in rows if r[0] % 10000 == 0] == list(range(start, prev+1, 10000)),
            "missing milestone")
    if offchain:
        require(prev >= 980000 and all(h % 10000 == 0 or h > prev-6 for h, *_ in rows), "bad history")
    return rows


def stage_bch(repo, run_dir, height, block_hash):
    return _stage(repo, run_dir, height, block_hash, False)


def stage_offchain(repo, run_dir, height, block_hash):
    return _stage(repo, run_dir, height, block_hash, True)


def _stage(repo, run_dir, height, block_hash, offchain):
    """A missing handoff must never interrupt BTC publication."""
    try:
        home = "quantum-offchain" if offchain else "quantum-bch-history"
        source = repo.parent.parent / "onchain" / home / "ready.json"
        if not source.exists():
            return False
        for path in (source.parent, source):
            info = path.lstat()
            require(info.st_uid == os.getuid() and not info.st_mode & 0o077
                    and (stat.S_ISREG if path == source else stat.S_ISDIR)(info.st_mode),
                    "untrusted handoff")
        require(info.st_size <= LIMIT, "oversize handoff")
        raw = source.read_bytes()
        rows = decode(raw, offchain=offchain)
        if rows[-1][:2] != [height, block_hash] or len(rows[-1][-1]) != len(SLIDER):
            return False
        dest = run_dir / "preparing" / (OFFCHAIN_DEST if offchain else DEST)
        dest.parent.mkdir(exist_ok=True, parents=True)
        with tempfile.TemporaryDirectory(dir=run_dir) as temp:
            file = Path(temp) / "supplement"
            file.write_bytes(raw)
            file.replace(dest)
        return True
    except Exception as exc:
        print(f"[Onchain] Skipping optional {'off-chain' if offchain else 'BCH'} aggregates at {height} ({type(exc).__name__}).")
        return False
