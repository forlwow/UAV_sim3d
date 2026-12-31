"""Post-seal DXR/Vulkan comparison of two complete nine-case docking batches."""

import argparse
import csv
import json
from itertools import takewhile
from pathlib import Path

from .score import load, metrics, save_csv, stats
from .truth import require

CASES = ["D5", "D7", "D8", "J1", "J2", "J3", "J4", "J5", "J6"]
SCENE = ("pane", "distance", "side", "dy", "light")


def batch_clock(root, total):
    if "wall_s" in total:
        return {"wall_s": round(total["wall_s"], 3), "lanes": 1, "source": "runner monotonic"}
    # The original DXR batch recorded concurrent jobs, not per-case wall times.
    events = (root.parent / "closed/batch.log").read_text().splitlines()
    active = set()
    start = end = None
    peak = 0
    for line in events:
        stamp, event, lane, *_ = line.split()
        h, m, s = map(int, stamp.split(":"))
        end = h * 3600 + m * 60 + s
        if start is None:
            start = end
        if event == "START":
            require(lane not in active, "overlapping jobs in one lane")
            active.add(lane)
            peak = max(peak, len(active))
        else:
            require(
                event == "END" and lane in active and line.endswith("sealed True"),
                "unfinished DXR job",
            )
            active.remove(lane)
    require(not active and start is not None, "incomplete batch log")
    return {
        "wall_s": (end - start) % 86400,
        "lanes": peak,
        "source": "closed/batch.log, whole seconds",
    }


def read_trace(path, key, result):
    with path.open(newline="") as f:
        trace = list(csv.DictReader(f))
    require(len(trace) == result["exposures"] and trace, f"{key}: missing exposures")
    for i, row in enumerate(trace):
        require(
            (row["key"], int(row["seq"]), float(row["t"])) == (key, i + 1, i / 5),
            f"{key}: invalid clock",
        )
        for name in ("yolo", "plugin", "quad", "fit_ok", "precise"):
            require(row[name] in ("True", "False"), f"{key}: invalid {name}")
            row[name] = row[name] == "True"
        for name in (
            "process_ms",
            "infer_ms",
            "pair_ms",
            "normal_deg",
            "estimate_dd_cm",
        ):
            row[name] = float(row[name]) if row.get(name) else None
    k = next((float(r["t"]) for r in trace if r["pressed"] == "k"), None)
    i = next((i for i, r in enumerate(trace) if r["stage"] == "DOCKED"), None)
    require((k is not None) == result["approved"], f"{key}: K mismatch")
    require((None if i is None else i / 5) == result["docked_s"], f"{key}: arrival mismatch")
    dock = [] if i is None else list(takewhile(lambda r: r["stage"] == "DOCKED", trace[i : i + 301]))
    require(
        len(dock) == result["samples"] and sum(not r["failures"] for r in dock) == result["in_bounds"],
        f"{key}: hold mismatch",
    )
    require(
        not result["accepted"]
        or (len(dock) == 301 and all(not r["failures"] for r in dock) and result["identity_ok"]),
        f"{key}: invalid pass",
    )
    elapsed = None if i is None else round(i / 5 - k, 4)
    require(result.get("k_dock_s", elapsed) == elapsed, f"{key}: K-to-dock mismatch")
    return trace, dock, {"k_s": k, "k_dock_s": elapsed}


def aggregate(keys, traces):
    all_frames = [r for k in keys for r in traces[k][0]]
    dock = [r for k in keys for r in traces[k][1]]
    data = metrics(all_frames)
    data.update(stats((traces[k][2]["k_dock_s"] for k in keys), "k_dock_s"))
    for name in ("dd_cm", "right_cm", "up_cm", "yaw_deg"):
        data.update(stats((abs(float(r[name])) for r in dock), "hold_abs_" + name))
    return data


def dxr_eyes_ok(origin, reason):
    """Historical audit/eyes.py accepts a missing right quad on YOLO-only sources."""

    def matches(side):
        iou = origin[side + "_polygon_iou"]
        return bool(iou) and float(iou) >= 0.5 and float(iou) > float(origin[side + "_polygon_other_iou"])

    if not matches("left"):
        return False
    if origin["right_polygon_iou"]:
        return matches("right")
    return origin["via"] == "yolo" and reason != "coarse_anchor"


def legacy_passes(root, case, result, identity):
    """Compare against DXR without altering the independent, stricter acceptance result."""
    if result["reason"] != "stereo_identity":
        return result["accepted"]
    if not result["pass60"] or result["bad_locks"] or result["bad_click"]:
        return False
    if len(identity["clicks"]) != 1 or identity["clicks"][0]["kind"] != "target":
        return False
    if any(
        identity[k]
        for k in (
            "wrong_motion",
            "suspect_motion",
            "unattributed_motion",
            "mislocked",
            "suspect_arrived",
            "wrong_review",
        )
    ):
        return False
    with (root / f"{case}-identity.csv").open(newline="") as f:
        rows = list(csv.DictReader(f))
    require(len(rows) == result["exposures"], "incomplete authorization audit")
    invalid = [r for r in rows if r["invalid_eye"] == "True"]
    require(len(invalid) == result["invalid_eye"] > 0, "missing rejected eye evidence")
    for r in invalid:
        src = int(r["authorization_seq"])
        require(
            1 <= src <= int(r["seq"]) and int(rows[src - 1]["seq"]) == src,
            "invalid eye reference",
        )
        if not dxr_eyes_ok(rows[src - 1], r["reason"]):
            return False
    return True


def read_batch(root):
    doc = load(root / "acceptance.json")
    cases, total = doc["cases"], doc["total"]
    require(
        sorted(cases) == CASES and total["cases"] == len(CASES),
        "need nine scored missions",
    )
    require((total["manual"] or {}).get("key") == "F9", "missing independent takeover case")
    traces = {k: read_trace(root / f"{k}-frames.csv", k, cases[k]) for k in CASES}
    passed = [k for k in CASES if cases[k]["accepted"]]
    docked = [k for k in CASES if cases[k]["docked_s"] is not None]
    require(
        len(docked) == total["docked"] and len(passed) == total["accepted"],
        "inconsistent counts",
    )
    all_stats = aggregate(CASES, traces)
    require(
        all(total[name] == value for name, value in all_stats.items() if name in total),
        "trace metrics do not match acceptance.json",
    )
    summary = {
        "directory": str(root),
        "batch": batch_clock(root, total),
        "total": total,
        "approved": sum(r["approved"] for r in cases.values()),
        "dxr_rules_passed": [k for k in CASES if legacy_passes(root, k, cases[k], doc["identity"][k])],
        "pass60": [k for k in CASES if cases[k]["pass60"]],
        "passed": passed,
        "docked": docked,
        "large_window_accepted": len(set(passed) - {"J3"}),
        "large_window_cases": 8,
        "all_cases": all_stats,
        "passed_only": aggregate(passed, traces),
    }
    audit = root.parent / "log/audit_eyes.json"
    if "invalid_eye" not in total and audit.exists():
        eyes = load(audit)["total"]
        require(
            eyes["commands"] == total["active"] and eyes["frames"] == total["exposures"],
            "wrong eye audit",
        )
        summary["legacy_eye_audit"] = {
            k: eyes[k] for k in ("locks", "problems", "left_commands", "right_commands")
        }
    return doc, traces, summary


def compare(reference, candidate):
    old, a, ref = read_batch(reference)
    new, b, cand = read_batch(candidate)
    common = sorted(set(ref["passed"]) & set(cand["passed"]))
    comparable = sorted(set(ref["dxr_rules_passed"]) & set(cand["dxr_rules_passed"]))
    rows = []
    changed_config = {}
    for k in CASES:
        left, right = old["cases"][k], new["cases"][k]
        require(all(left[n] == right[n] for n in SCENE), f"{k}: scene mismatch")
        require(
            all(int(x["delay_ms"]) == int(y["delay_ms"]) for x, y in zip(a[k][0], b[k][0])),
            f"{k}: delay mismatch",
        )
        p, q = [
            doc["config"][k if k in doc["config"] else r["file"]] for doc, r in ((old, left), (new, right))
        ]
        if p != q:
            changed_config[k] = {
                n: [p.get(n), q.get(n)] for n in sorted(p.keys() | q.keys()) if p.get(n) != q.get(n)
            }
        for label, case, trace in (("reference", left, a), ("candidate", right, b)):
            fields = (
                *SCENE,
                "selected",
                "approved",
                "start_s",
                "docked_s",
                "accepted",
                "reason",
                "identity_ok",
                "wrong_motion",
                "mislocked",
                "strict_from_dock_s",
                "in_bounds",
                "samples",
                "first_exceed_seq",
                "failed_axes",
                "end_d_m",
                "dmin",
                "dmax",
                "max_right_cm",
                "max_up_cm",
                "max_yaw_deg",
                "exposures",
                "active",
            )
            row = dict(
                case=k,
                version=label,
                dxr_rules_passed=k in (ref if label == "reference" else cand)["dxr_rules_passed"],
                **{f: case[f] for f in fields},
                **trace[k][2],
                wall_s=case.get("wall_s"),
            )
            row.update(aggregate([k], trace))
            rows.append(row)
    ref["common_dxr_rules"] = aggregate(comparable, a)
    cand["common_dxr_rules"] = aggregate(comparable, b)
    ref["common_passed"] = aggregate(common, a)
    cand["common_passed"] = aggregate(common, b)
    return {
        "reference": ref,
        "candidate": cand,
        "common_passed": common,
        "common_dxr_rules": comparable,
        "dxr_rules_lost": sorted(set(ref["dxr_rules_passed"]) - set(cand["dxr_rules_passed"])),
        "dxr_rules_gained": sorted(set(cand["dxr_rules_passed"]) - set(ref["dxr_rules_passed"])),
        "gained": sorted(set(cand["passed"]) - set(ref["passed"])),
        "lost": sorted(set(ref["passed"]) - set(cand["passed"])),
        "plugin_match": old["plugin"] == new["plugin"],
        "changed_config": changed_config,
        "scope": "Simulation time from K to first DOCKED. Frame-pooled fitting/timing on APPROACH and DOCKED. Absolute hold errors on the first contiguous DOCKED segment (up to 301 samples). Batch wall time includes F9 and startup, excludes scoring. Different concurrency, renderers, hardware and case lengths preclude attributing wall-time differences to GPU alone.",
    }, rows


def main():
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument("--dry-run", action="store_true", required=True)
    for arg in ("--reference", "--candidate", "--out"):
        cli.add_argument(arg, type=Path, required=True)
    args = cli.parse_args()
    report, rows = compare(args.reference, args.candidate)
    args.out.mkdir(exist_ok=False, parents=True)
    save_csv(args.out / "paired.csv", rows)
    (args.out / "report.json").write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")
    for label in ("reference", "candidate"):
        d = report[label]
        print(
            label,
            {
                k: d["total"][k]
                for k in (
                    "accepted",
                    "selected",
                    "started",
                    "docked",
                    "wrong_motion",
                    "mislocked",
                )
            },
            d["batch"],
            "historical DXR rules",
            d["dxr_rules_passed"],
        )
    print(
        "common",
        report["common_passed"],
        "gained",
        report["gained"],
        "lost",
        report["lost"],
        "plugin match",
        report["plugin_match"],
        "changed config",
        report["changed_config"],
    )


if __name__ == "__main__":
    main()
