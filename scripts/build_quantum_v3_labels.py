"""Offline, one-time import of the frozen public labels into the v3 group namespace.

Requires embit 0.8.0 for mainnet address decoding. Run only on the producer
with its existing private alias file. No network access or database writes.
"""
import argparse
import base64
from collections import defaultdict
import csv
import hashlib
import hmac
import io
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = ROOT / "webapps/quantum_exposure/webapp_data"
sys.path.insert(0, str(ARCHIVE.parent / "pipeline"))
from quantum_v2_analysis import hash160, valid_pubkey

SOURCE = "0df863b4b2db1b861fc59930509c49097fe87546b3a8f217be46457fc009b17d"
TAXONOMY = "5518d2260d13d8eb361bee14b94ebec9d298cc99f6524551a842a637cdda61e9"


def verified(path, expected):
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError("Unrecognized public label source")
    return raw.decode("utf-8")


def group_key(value):
    """Mirror Record::key for standard mainnet destinations only."""
    from embit.script import Script

    if len(value) in (66, 130):
        key = bytes.fromhex(value)
        if not valid_pubkey(key):
            raise ValueError("Invalid archived public key")
        return b"\x0a" + hash160(key)
    script = Script.from_address(value)
    if script.address() != value:
        raise ValueError("Expected a canonical mainnet address")
    family = script.script_type()
    if family == "p2pkh":
        return b"\x0a" + script.data[3:23]
    if family == "p2sh":
        return b"\x0c" + script.data[2:22]
    domain = {"p2wpkh": 10, "p2wsh": 14, "p2tr": 15}[family]
    return bytes([domain]) + script.data[2:]


def collect(rows):
    labels = {}
    for row in rows:
        label = row["identity"].strip()
        if label.lower() in ("", "unidentified", "unknown", "none") or label.isdigit():
            continue
        keys = {group_key(v.strip()) for v in row["display_group_ids"].split("|")}
        if len(keys) != 1:
            raise ValueError("A labelled row resolves to multiple destinations")
        key = keys.pop()
        if labels.setdefault(key, label) != label:
            raise ValueError("Conflicting labels for a single destination")
    return labels


def catalog(labels, groups, alias_key):
    if len(alias_key) != 32:
        raise ValueError("Expected the existing 32-byte producer alias key")
    members = defaultdict(list)
    seen = set()
    for key, name in labels.items():
        # Same 16 bytes as Dashboard::alias, without its display prefix.
        token = hmac.digest(alias_key, key, "sha256")[:16]
        if token in seen:
            raise ValueError("Duplicate group token")
        seen.add(token)
        members[name].append(token)
    categories = {category: sorted(set(names) & members.keys()) for category, names in groups.items()}
    assigned = [name for names in categories.values() for name in names]
    if sorted(assigned) != sorted(members):
        raise ValueError("Every label needs exactly one category")
    return {
        "grouping_version": "v3-group-key-v1",
        "groups": {k: v for k, v in categories.items() if v},
        "members": {k: base64.b64encode(b"".join(sorted(v))).decode("ascii") for k, v in members.items()},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--alias-file", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    source = verified(ARCHIVE / "961000/dashboard_pubkeys_ge_1btc.csv", SOURCE)
    taxonomy = json.loads(verified(ARCHIVE / "identity_groups.json", TAXONOMY))
    labels = collect(csv.DictReader(io.StringIO(source)))
    result = catalog(labels, taxonomy["groups"], args.alias_file.read_bytes())
    raw = (json.dumps(result, separators=(",", ":"), sort_keys=True) + "\n").encode()
    digest = hashlib.sha256(raw).hexdigest()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    (args.output_dir / f"entity-labels-{digest}.json").write_bytes(raw)
    print(len(labels), "groups,", len(result["members"]), "labels,", len(raw), "bytes,", digest)


if __name__ == "__main__":
    main()
