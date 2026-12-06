#!/usr/bin/env python3
"""Estimate Patoshi-pattern support, not a probability of miner identity."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
from pathlib import Path

import numpy as np

VERSION = "trajectory-v2"
GROUP = 144
PURGE = 24
FOLDS = 10
WINDOW = 8.0
DECAY = 4.0
TUBE = 24.0
BIN = 20.0
MAX_SLOPE = 6000.0
NBINS = int(MAX_SLOPE / BIN) + 1
KERNEL = np.asarray([1, 4, 6, 4, 1], dtype=float) / 16
CLOSE = math.log2(1.5)


def line_support(dt, dx, min_gap):
    """Best local trajectory through the query, refined in a fixed-width tube."""
    valid = (np.abs(dt) >= min_gap) & (np.abs(dt) <= WINDOW)
    dt, dx = dt[valid], dx[valid]
    slopes = dx / dt
    valid = (slopes >= 0) & (slopes <= MAX_SLOPE)
    dt, dx, slopes = dt[valid], dx[valid], slopes[valid]
    if len(dt) < 3:
        return 0.0
    weights = np.exp(-np.abs(dt) / DECAY)
    bins = (slopes / BIN).astype(int)
    left = dt < 0
    votes = []
    for side in (left, ~left):
        histogram = np.bincount(bins[side], weights=weights[side], minlength=NBINS)
        votes.append(np.convolve(histogram, KERNEL, mode="same"))
    before, after = votes
    # Reward consistent continuation across the query, but allow endpoints.
    objective = before + after + np.sqrt(before * after)
    candidates = np.argpartition(objective, -3)[-3:]
    best = 0.0
    for peak in candidates:
        slope = (float(peak) + 0.5) * BIN
        coarse = np.abs(slopes - slope) <= 1.5 * BIN
        if np.count_nonzero(coarse) < 3:
            continue
        for mask in (coarse, None):
            if mask is None:
                mask = np.abs(dx - slope * dt) <= TUBE
            if np.count_nonzero(mask) < 3:
                break
            w, d, x = weights[mask], dt[mask], dx[mask]
            slope = float(np.sum(w * d * x) / np.sum(w * d * d))
        residual = dx - slope * dt
        mask = np.abs(residual) <= TUBE
        if np.count_nonzero(mask) < 3:
            continue
        weighted = weights[mask] * np.exp(-0.5 * (residual[mask] / TUBE) ** 2)
        sides = left[mask]
        a, b = float(weighted[sides].sum()), float(weighted[~sides].sum())
        best = max(best, a + b + math.sqrt(a * b))
    return best


def nonce_in_range(nonce):
    low = int(nonce) & 255
    return low <= 9 or 19 <= low <= 58


def verdict(height_support, time_support, in_range):
    hp, hn = height_support
    tp, tn = time_support
    if max(hp, hn) < 2:
        return None, "insufficient"
    height = math.log2((hp + 1) / (hn + 1))
    has_time = max(tp, tn) >= 2
    time = math.log2((tp + 1) / (tn + 1)) if has_time else 0
    geometry = 0.75 * height + 0.25 * time if has_time else height
    # Bounded supporting evidence, never a substitute for a competing fit.
    evidence = geometry + (0.25 if in_range else -0.5)
    score = 0.5 + 0.5 * math.tanh(evidence / 3.0)
    if abs(height) < CLOSE or (has_time and height * time < 0 and abs(time) >= CLOSE):
        band = "ambiguous"
    elif height < 0:
        band = "weak"
    elif not in_range or not has_time or time < CLOSE:
        band = "ambiguous"
    else:
        band = "strong"
    return score, band


def fold_reference(heights, fold):
    h = np.asarray(heights)
    # Remove every held-out window plus both neighboring buffers from both axes.
    return (((h - PURGE) // GROUP) % FOLDS != fold) & (((h + PURGE) // GROUP) % FOLDS != fold) & ((h // GROUP) % FOLDS != fold)


def run(input_path, block_path, output_path, report_path):
    with input_path.open(newline="") as f:
        rows = list(csv.DictReader(f))
    with block_path.open(newline="") as f:
        blocks = {int(r["block_height"]): r for r in csv.DictReader(f)}
    heights = np.asarray([int(r["height"]) for r in rows])
    assert np.array_equal(heights, np.arange(len(rows)))
    labels = np.asarray([r["patoshi_updated"] == "1" for r in rows])
    heights_axis = heights / 144.0
    times = np.asarray([int(r["timestamp"]) for r in rows], dtype=float) / 86400.0
    extranonces = np.asarray([int(r["extranonce"]) for r in rows], dtype=float)
    nonces = np.asarray([int(blocks[h]["nonce"]) for h in heights])
    folds = (heights // GROUP) % FOLDS
    # Controls sampled uniformly by height, limited to eras where the pattern
    # is labeled, not distant easy negatives. Score every updated candidate.
    positive_heights = heights[labels]
    era = (heights >= positive_heights[0]) & (heights <= positive_heights[-1])
    controls = era & ~labels & ((heights % 5) == 2)
    probes = np.isin(heights, [30150, 30172, 30178])
    output = {}
    counts = {}
    diagnostics = {}
    for fold in range(FOLDS):
        ref = fold_reference(heights, fold)
        queries = np.flatnonzero((folds == fold) & (labels | controls | probes))
        assert not np.any(ref[queries])
        axes = []
        for coordinates, gap in ((heights_axis, 1/144), (times, 10/1440)):
            axis_sources = []
            for klass in (True, False):
                idx = np.flatnonzero(ref & (labels == klass))
                idx = idx[np.argsort(coordinates[idx], kind="stable")]
                axis_sources.append((coordinates[idx], extranonces[idx]))
            axes.append((coordinates, gap, axis_sources))
        for i in queries:
            supports = []
            for coordinate, gap, sources in axes:
                q = coordinate[i]
                vals = []
                for sx, sy in sources:
                    a = np.searchsorted(sx, q - WINDOW)
                    b = np.searchsorted(sx, q + WINDOW, side="right")
                    vals.append(line_support(sx[a:b] - q, sy[a:b] - extranonces[i], gap))
                supports.append(vals)
            score, band = verdict(*supports, nonce_in_range(nonces[i]))
            if labels[i]:
                output[i] = (score, band)
            if labels[i] or controls[i]:
                era_name = "early" if i < 20000 else "middle" if i < 40000 else "late"
                k = f"{era_name}:{'updated' if labels[i] else 'control'}"
                counts.setdefault(k, {}).setdefault(band, 0)
                counts[k][band] += 1
            if probes[i]:
                diagnostics[str(i)] = {"score": score, "band": band, "height": supports[0], "timestamp": supports[1], "header_nonce_low_byte": int(nonces[i]) & 255}
    with output_path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["height", "block_hash", "score", "band"])
        for h, (score, band) in sorted(output.items()):
            w.writerow([h, blocks[h]["block_hash"], "" if score is None else f"{score:.6f}", band])
    fingerprint = hashlib.sha256()
    for h, t, r in zip(heights, times, rows):
        fingerprint.update(f"{h},{r['timestamp']},{r['extranonce']},{r['patoshi_updated']},{blocks[h]['block_hash']}\n".encode())
    report = {"version": VERSION, "reference_sha256": fingerprint.hexdigest(), "geometry_label_checks": counts, "excluded_probes": diagnostics}
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def self_test():
    # Two true lines crossing at the candidate; a header hit must not hide ambiguity.
    dt = np.r_[np.linspace(-6, -0.8, 30), np.linspace(0.8, 6, 30)]
    good = line_support(dt, dt * 1100, 1 / 144)
    other = line_support(dt, dt * 200, 1 / 144)
    weak = line_support(dt[::6], dt[::6] * 200, 1 / 144)
    assert good > 12 and other > 12 and good > 3 * weak
    assert verdict((good, other), (good, other), True)[1] == "ambiguous"
    assert verdict((good, weak), (good, weak), True)[1] == "strong"
    assert verdict((weak, good), (weak, good), True)[1] == "weak"
    assert verdict((good, weak), (weak, good), True)[1] == "ambiguous"
    assert verdict((good, weak), (good, weak), False)[1] == "ambiguous"
    assert verdict((0, 0), (good, weak), True) == (None, "insufficient")
    candidate = (4 * GROUP + 72)
    ref = fold_reference(np.arange(1600), 4)
    assert not ref[candidate] and not ref[4 * GROUP - PURGE]
    assert ref[4 * GROUP - PURGE - 1] and not ref[5 * GROUP + PURGE - 1]


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("dashboard_csv", type=Path, nargs="?")
    cli.add_argument("block_csv", type=Path, nargs="?")
    cli.add_argument("output_csv", type=Path, nargs="?")
    cli.add_argument("report_json", type=Path, nargs="?")
    cli.add_argument("--self-test", action="store_true")
    args = cli.parse_args()
    if args.self_test:
        self_test()
        print("Synthetic trajectory crossing, weak support, nonce and split tests passed.")
    else:
        if None in (args.dashboard_csv, args.block_csv, args.output_csv, args.report_json):
            cli.error("provide all four paths")
        self_test()
        print(json.dumps(run(args.dashboard_csv, args.block_csv, args.output_csv, args.report_json), indent=2))
