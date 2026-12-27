"""Build the public explorer catalogs offline with embit 0.8.0.

Inputs stay on the producer. Programs are one hex-encoded Record::key per
line. The other two files contain one hex public key or bare multisig output
script per line. Only destinations for published, funded families can leave.
"""
import argparse
from collections import defaultdict
import csv
import gzip
import hashlib
import hmac
import io
import json
from pathlib import Path
import re
import sys

from embit.script import Script
from build_quantum_v3_labels import group_key, hash160
from quantum_v2_analysis import parse_multisig

sys.path.insert(0, str(Path(__file__).parent / "automation"))
import _v3_transport as wire

VERSION = "v3-group-key-v1"
STANDARD = {
    "P2PKH": (10, 20, "76a914", "88ac"),
    "P2WPKH": (10, 20, "0014", ""),
    "P2SH": (12, 20, "a914", "87"),
    "P2WSH": (14, 32, "0020", ""),
    "P2TR": (15, 32, "5120", ""),
}


def required(data):
    def load(name):
        return (data / name).read_bytes()

    manifest = json.loads(load("published_generation.json"))
    tip = manifest["snapshot_blockheight"]
    families = defaultdict(set)
    top = set()
    for height in wire.history_heights(tip):
        provenance = manifest["metadata"]["methodology_by_snapshot"][str(height)]
        if provenance["grouping_version"] != VERSION:
            raise ValueError("Incompatible grouping rules")
        names = ["dashboard_pubkeys_ge_1btc_top100.csv"]
        if height == tip:
            names.append(wire.DETAIL)
        for filename in names:
            name = f"{height}/{filename}"
            spec = manifest["artifacts"][name]
            raw = wire.decode(name, spec, load(wire.wire_path(name, spec)), load)
            seen = set()
            for row in csv.DictReader(io.StringIO(raw.decode())):
                match = re.fullmatch(r"group-([a-f0-9]{32})", row["display_group_ids"])
                if not match or match[1] in seen:
                    raise ValueError("Invalid or duplicate group in a snapshot")
                token = match[1]
                seen.add(token)
                by_type = json.loads(row["exposed_supply_sats_by_script_type"])
                if sum(by_type.values()) != int(row["exposed_supply_sats"]):
                    raise ValueError("Script totals differ from the published balance")
                families[token].update(family for family, sats in by_type.items() if sats > 0)
            if len(seen) != spec["rows"]:
                raise ValueError("Unexpected row count")
            if filename != wire.DETAIL:
                top.update(seen)
    return families, top


def destination(key, family):
    domain, size, prefix, suffix = STANDARD[family]
    if len(key) != size + 1 or key[0] != domain:
        raise ValueError("Incompatible destination and script family")
    script = Script(bytes.fromhex(prefix) + key[1:] + bytes.fromhex(suffix))
    address = script.address()
    if Script.from_address(address).data != script.data:
        raise ValueError("Address did not round trip")
    return address


def resolve(needed, alias_key, programs, pubkeys, multisig):
    if len(alias_key) != 32:
        raise ValueError("Invalid producer configuration")
    result = defaultdict(dict)
    matched = {}

    def token_for(key):
        token = hmac.digest(alias_key, key, "sha256")[:16].hex()
        if token in needed and matched.setdefault(token, key) != key:
            raise ValueError("Ambiguous group identifier")
        return token

    def add(token, family, text):
        if result[token].setdefault(family, text) != text:
            raise ValueError("Ambiguous destination")

    for key in programs:
        token = token_for(key)
        for family in needed.get(token, ()):
            if family in STANDARD:
                add(token, family, destination(key, family))
    for pubkey in pubkeys:
        token = token_for(group_key(pubkey.hex()))
        if "P2PK" in needed.get(token, ()):
            add(token, "P2PK", pubkey.hex())
    for raw in multisig:
        if not parse_multisig(raw):
            raise ValueError("Expected a bare multisig script")
        # Source grouping uses the decoder's P2SH label. The actual output
        # is bare, so the explorer must use the hash of its locking script.
        label = Script(b"\xa9\x14" + hash160(raw) + b"\x87").address() + " (DSMS)"
        token = token_for(b"\x10" + hashlib.sha256(label.encode()).digest())
        if "Other" in needed.get(token, ()):
            add(token, "Other", "sha256:" + hashlib.sha256(raw).hexdigest())
    missing = sum(len(types - result[token].keys()) for token, types in needed.items())
    if missing:
        raise ValueError(f"{missing} unresolved group/script pairs")
    return result


def write(directory, tier, rows):
    payload = {"grouping_version": VERSION, "entries": rows}
    data = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()
    raw = gzip.compress(data, compresslevel=6, mtime=0)
    digest = hashlib.sha256(raw).hexdigest()
    directory.mkdir(parents=True, exist_ok=True)
    (directory / f"destinations-{digest}.json.bin").write_bytes(raw)
    print(tier, len(rows), "groups,", len(raw), "bytes,", len(data), "decoded,", digest)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("data", "alias-file", "programs", "pubkeys", "multisig", "output-dir"):
        parser.add_argument("--" + arg, type=Path, required=True)
    args = parser.parse_args()
    needed, top = required(args.data)

    def records(path):
        with path.open("rt", encoding="ascii") as f:
            for line in f:
                yield bytes.fromhex(line.strip())

    rows = resolve(needed, args.alias_file.read_bytes(), records(args.programs),
                   records(args.pubkeys), records(args.multisig))
    write(args.output_dir, "summary", {key: rows[key] for key in top})
    write(args.output_dir, "detail", {key: rows[key] for key in rows.keys() - top})


if __name__ == "__main__":
    main()
