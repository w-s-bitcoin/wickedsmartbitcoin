"""Build a v3 history from verified snapshot summaries, independent of rollback depth."""
import csv
from pathlib import Path

if __package__:
    from . import _v3_transport as wire
    from ._v3_pilot import SUMMARY
else:
    import _v3_transport as wire
    from _v3_pilot import SUMMARY


def restore_milestones(root, latest, previous, load, canonical_hash):
    """Copy only earlier milestones. A missing or forked milestone needs a rebuild."""
    for height in wire.history_heights(latest)[:-1]:
        meta = previous["metadata"]["methodology_by_snapshot"].get(str(height))
        if not meta or meta["block_hash"] != canonical_hash(height):
            raise ValueError(f"Rebuild historical snapshot {height}")
        folder = Path(root) / str(height)
        folder.mkdir()
        for name in SUMMARY:
            key = f"{height}/{name}"
            obj = previous["artifacts"][key]
            data = wire.decode(key, obj, load(wire.wire_path(key, obj)), load)
            (folder / name).write_bytes(data)


def write_catalogs(root, latest, fields):
    """The index is newest first. The chart is chronological with one grid per height."""
    heights = wire.history_heights(latest)
    timestamps = {}
    with (root / wire.HISTORY).open("w", newline="") as history:
        writer = csv.DictWriter(history, fields, extrasaction="ignore", lineterminator="\n")
        writer.writeheader()
        for height in heights:
            folder = root / str(height)
            with (folder / "dashboard_snapshot_meta.csv").open(newline="") as stream:
                meta, = csv.DictReader(stream)
            if int(meta["snapshot_blockheight"]) != height or int(meta["snapshot_time"]) <= 0:
                raise ValueError(f"Unexpected snapshot metadata at {height}")
            timestamps[height] = int(meta["snapshot_time"])
            with (folder / "dashboard_pubkeys_aggregates.csv").open(newline="") as stream:
                rows = list(csv.DictReader(stream))
            if len(rows) != wire.GRID_ROWS or len({
                (row["balance_filter"], row["script_type_filter"], row["spend_activity_filter"])
                for row in rows
            }) != wire.GRID_ROWS:
                raise ValueError(f"Incomplete historical grid at {height}")
            for row in rows:
                writer.writerow(dict(row, snapshot=height))
    with (root / "snapshots_index.csv").open("w", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(("snapshot_blockheight", "snapshot_time"))
        writer.writerows((h, timestamps[h]) for h in reversed(heights))
    (root / "latest_snapshot.txt").write_text(f"{latest}\n")
    return heights[:-1]
