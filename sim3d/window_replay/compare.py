"""Compare compact remote frame tables with a sealed local replay of the same exposures."""

import base64
import csv
import json
from argparse import ArgumentParser
from pathlib import Path

import numpy as np

from .runner import check, lines, sha
from .score import box_values, command, signatures, table


def match(old, new):
    """Pair all boxes within an exposure by descending IoU, regardless of score ordering."""
    old, new = old.astype(float), new.astype(float)
    extent = np.minimum(old[:, None, 2:4], new[:, 2:4]) - np.maximum(old[:, None, :2], new[:, :2])
    intersection = np.prod(np.maximum(extent, 0), axis=-1)

    def area(x):
        return np.prod(x[:, 2:4] - x[:, :2], axis=-1)

    union = area(old)[:, None] + area(new) - intersection
    iou = intersection / np.maximum(union, 1.0e-12)
    left, right = set(range(len(old))), set(range(len(new)))
    matched = []
    for idx in np.argsort(-iou.ravel(), kind="stable"):
        i, j = np.unravel_index(idx, iou.shape)
        if iou[i, j] < 0.5:
            break
        if i in left and j in right:
            left.remove(i)
            right.remove(j)
            delta = abs(old[i] - new[j])
            matched.append((float(iou[i, j]), float(delta[:4].max()), float(delta[4]), int(i != j)))
    return matched, len(left), len(right)


def stats(matches):
    result = {
        "matched": len(matches),
        "edge_gt_1px": sum(m[1] > 1 for m in matches),
        "changed_rank": sum(m[3] for m in matches),
    }
    for index, name, tail in ((0, "iou", 5), (1, "edge_px", 95), (2, "confidence", 95)):
        for q in (50, tail, 0 if tail == 5 else 100):
            result[f"{name}_p{q}"] = (
                round(float(np.percentile([m[index] for m in matches], q)), 9) if matches else None
            )
    return result


def compare(reference, scores, output=None):
    orig = json.loads((reference / "manifest.json").read_bytes())
    new = json.loads((scores / "report.json").read_bytes())
    cases, all_matches, frames = {}, [], []
    for k, case in new["cases"].items():
        check(orig["cases"][k]["source_sha256"] == case["source_sha256"], f"other input: {k}")
        pred, log = f"pred/{k}.jsonl", f"trial/{k}/detection.jsonl"
        for name in (pred, log):
            check(sha(reference / name) == orig["files"][name], f"broken reference: {name}")
        rows, det = lines(reference / pred), lines(reference / log)
        with (scores / f"{k}-frames.csv").open(newline="") as f:
            actual = list(csv.DictReader(f))
        check(len(rows) == len(det) == len(actual) == case["frames"], f"incomplete case: {k}")
        comparisons, matches = [], []
        for old, detection, r in zip(rows, det, actual):
            check(old["seq"] == detection["seq"] == int(r["seq"]), f"other frame: {k}")
            sig = signatures(old, detection)
            changed = {
                field: sig[field + "_sha256"] != r[field + "_sha256"] for field in ("boxes", "quads")
            }
            changed.update(
                stage=old["stage"] != r["stage"],
                reason=old["reason"] != r["reason"],
                command=bool(np.max(abs(command(old) - json.loads(r["velocity"]))) > 1.0e-10),
            )
            raw = base64.b64decode(r["boxes_f32"], validate=True)
            new_boxes = np.frombuffer(raw, dtype="<f4").reshape(-1, 5)
            paired, missing, added = match(box_values(detection), new_boxes)
            matches.extend(paired)
            comparisons.append(
                dict(case=k, seq=old["seq"], **changed, removed=missing, added=added, **stats(paired))
            )
        counts = ("boxes", "quads", "stage", "reason", "command", "removed", "added")
        diff = {f: sum(row[f] for row in comparisons) for f in counts}
        diff.update(
            frames=len(rows),
            first_command=next((c["seq"] for c in comparisons if c["command"]), None),
            **stats(matches),
        )
        cases[k] = diff
        frames.extend(comparisons)
        if k != "F9":
            all_matches.extend(matches)
    if output:
        table(output, frames)
    totals = {f: sum(case[f] for k, case in cases.items() if k != "F9") for f in ("frames", *counts)}
    totals.update(stats(all_matches))
    return {"cases": cases, "nine": totals}


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--dry-run", required=True, action="store_true")
    parser.add_argument("--reference", type=Path, required=True)
    parser.add_argument("--scores", type=Path, required=True)
    parser.add_argument("--frames", type=Path, help="Write per-frame comparison CSV (new file)")
    args = parser.parse_args()
    print(json.dumps(compare(args.reference, args.scores, args.frames), indent=2))
