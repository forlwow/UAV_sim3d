"""Post-seal audit. No detector, controller or renderer imports in this process."""

import base64
import csv
import hashlib
import json
from argparse import ArgumentParser
from pathlib import Path

import numpy as np

from sim3d.window_loop.scene import Scene, good, project

from .runner import capture_inputs, check, dump, lines, sha

EPS = 1e-8


def table(path, rows):
    with path.open("x", newline="") as f:
        w = csv.DictWriter(f, fieldnames=rows[0].keys())
        w.writeheader()
        w.writerows(rows)


def percentile(rows, key, q=95):
    values = [abs(float(r[key])) for r in rows if r[key] is not None]
    return round(float(np.percentile(values, q)), 5) if values else None


def command(row):
    return np.asarray([*row["command"]["v"], row["command"]["yaw_rate"]], float)


def digest(value):
    raw = json.dumps(value, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()
    return hashlib.sha256(raw).hexdigest()


def box_values(detection):
    # Preserve the detector's native float32 precision, including scores near cutoff.
    boxes = np.asarray(detection["boxes"], dtype="<f4").reshape(-1, 4)
    scores = np.asarray(detection["scores"], dtype="<f4")
    return np.column_stack((boxes, scores)).astype("<f4", copy=False)


def pack_boxes(detection):
    return base64.b64encode(box_values(detection).tobytes()).decode("ascii")


def signatures(row, detection):
    return {
        "quads_sha256": digest([row.get("raw_quad"), row.get("right_quad")]),
        "boxes_sha256": digest([detection["boxes"], detection["scores"]]),
    }


def case_rows(run, key, info):
    src = Path(info["source"])
    job = src.parents[1]
    trial = run / "trial" / key
    evidence = json.loads((job / "score.json").read_bytes())["evidence"]
    for name in (
        "plan.json",
        "geometry.json",
        "poses.jsonl",
        "camera.json",
        "render.done",
        f"pred/{key}.jsonl",
    ):
        check(sha(job / name) == evidence[name], f"changed source {key}: {name}")
    check(sha(src) == info["source_sha256"] and not info["errors"], f"invalid run: {key}")
    plan = json.loads((job / "plan.json").read_bytes())[key]
    poses = lines(job / "poses.jsonl")
    check(len(poses) == int((job / "render.done").read_text()) and plan["hz"] == 5, f"capture count: {key}")
    scene = Scene(
        json.loads((job / "geometry.json").read_bytes())["panes"],
        plan["pane"],
        json.loads((job / "camera.json").read_bytes()),
    )
    rows = lines(run / "pred" / f"{key}.jsonl")
    cfg = json.loads((trial / "config.json").read_bytes())
    detections = lines(trial / "detection.jsonl")
    original = lines(src)
    events = lines(trial / "events.jsonl")
    with (trial / "timing.csv").open(newline="") as f:
        times = list(csv.DictReader(f))
    check(
        len(rows) == len(original) == info["frames"] == plan["samples"] == len(times) == len(detections),
        f"incomplete {key}",
    )
    click = next((e for e in events if e["event"] == "select"), {})
    approved = next(
        (
            e["seq"]
            for e in events
            if e["event"] == "keys"
            and "k" in e["keys"].lower()
            and e["before"] == "READY"
            and e["after"] == "PENDING"
        ),
        None,
    )
    delivered = set()
    detail = []
    for seq, (row, old, timing) in enumerate(zip(rows, original, times), 1):
        pose = poses[row["index"]]
        check(
            seq == row["seq"] == int(timing["seq"])
            and (seq - 1) / 5 == row["t"]
            and pose["target"] == plan["pane"]
            and pose["index"] == row["index"] == plan["offset"] + seq - 1
            and capture_inputs(row) == capture_inputs(old),
            f"exposure mismatch: {key} #{seq}",
        )
        check(detections[seq - 1]["seq"] == seq, f"misaligned detection: {key} #{seq}")
        frame = project(scene, pose, row, click)
        frame.update(
            signatures(row, detections[seq - 1]),
            velocity=json.dumps(command(row).tolist()),
            boxes_f32=pack_boxes(detections[seq - 1]),
        )
        current = row["source_seq"]
        if current is not None:
            check(
                max(delivered, default=0) < current <= seq
                and rows[current - 1]["sampled_delay_ms"]
                <= 200 * (seq - current) + EPS
                <= 1000 * cfg["max_age_s"] + EPS,
                f"delivery: {key} #{seq}",
            )
            delivered.add(current)
        motion = bool(np.any(abs(command(row)) > EPS))
        auth = motion or row["command"]["arrived"]
        origin = (row["command"].get("anchor_seq") or current) if auth else None
        invalid = auth and (
            origin not in delivered
            or not approved
            or origin <= approved
            or row["stage"] not in ("APPROACH", "DOCKED")
        )
        if auth and row["command"].get("anchor_seq") is not None:
            age = (seq - origin) / 5
            invalid |= (
                row["command"]["reason"] != "landmark_hold"
                or not row["lock_valid"]
                or not 0 < age <= cfg["hover_prediction_s"] + EPS
                or abs(row["command"]["anchor_age_s"] - age) > EPS
            )
        source = detail[origin - 1] if origin and origin < seq else frame if origin == seq else {}
        pair = [(source.get(side + "_iou"), source.get(side + "_other_iou")) for side in ("left", "right")]
        called = bool(timing["inference_ms"])
        frame.update(
            seq=seq,
            stage=row["stage"],
            reason=row["reason"],
            active=motion,
            ready=row["stage"] == "READY",
            approved=approved == seq,
            lock_valid=row["lock_valid"],
            review=row["rechecking"],
            authorized_by=origin,
            invalid_authorization=invalid,
            wrong_auth=auth and any(iou is not None and not good((iou, other)) for iou, other in pair),
            cross_auth=auth and any((other or 0.0) >= 0.30 for _, other in pair),
            missing_auth=auth and any(iou is None for iou, _ in pair),
            called=called,
            processing_ms=float(timing["processing_ms"]) if called else None,
            inference_ms=float(timing["inference_ms"]) if called else None,
            diff_command=bool(np.max(abs(command(row) - command(old))) > 1.0e-10),
            diff_stage=row["stage"] != old["stage"],
            diff_left=row.get("raw_quad") != old.get("raw_quad"),
            diff_right=row.get("right_quad") != old.get("right_quad"),
        )
        detail.append(frame)
    if key == "F9":
        takeover = next(i for i, r in enumerate(original) if "m" in r["keys"].lower())
        check(
            any(r["active"] for r in detail[:takeover])
            and all(r["stage"] == "MANUAL" and not r["active"] for r in detail[takeover:]),
            "F9 failed",
        )
    return detail


def summary(rows):
    result = {
        key: sum(bool(r[key]) for r in rows)
        for key in (
            "active",
            "left_complete",
            "right_complete",
            "bad_click",
            "bad_lock",
            "wrong_auth",
            "cross_auth",
            "missing_auth",
            "invalid_authorization",
            "diff_command",
            "diff_stage",
            "diff_left",
            "diff_right",
        )
    }
    result.update(
        frames=len(rows),
        calls=sum(r["called"] for r in rows),
        review_ticks=sum(r["review"] for r in rows),
        lock_ticks=sum(r["lock_valid"] for r in rows),
        estimates=sum(r["plane_cm"] is not None for r in rows),
    )
    for name in ("processing_ms", "inference_ms", "plane_cm", "normal_deg", "center_cm", "depth_cm"):
        for q in (50, 95):
            quantity, units = name.split("_")
            result[f"{quantity}_p{q}_{units}"] = percentile(rows, name, q)
    return result


def score(run):
    manifest = json.loads((run / "manifest.json").read_bytes())
    for name, digest in manifest["files"].items():
        check(sha(run / name) == digest, f"changed replay {name}")
    out = run / "scores"
    out.mkdir()
    cases = {}
    all_rows = []
    for key, info in sorted(manifest["cases"].items()):
        rows = case_rows(run, key, info)
        table(out / f"{key}-frames.csv", rows)
        rec = summary(rows)
        for metric, field in (
            ("selected", "selected"),
            ("approved", "approved"),
            ("ready", "ready"),
            ("moved", "active"),
        ):
            rec[metric] = any(r[field] for r in rows)
        rec.update(
            source_sha256=info["source_sha256"],
            case=key,
            end=rows[-1]["stage"],
            reason=rows[-1]["reason"],
            wall_s=info["wall_s"],
            first_diff_command=next((r["seq"] for r in rows if r["diff_command"]), None),
            first_docked_seq=next((r["seq"] for r in rows if r["stage"] == "DOCKED"), None),
        )
        cases[key] = rec
        if key != "F9":
            all_rows.extend(rows)
    totals = summary(all_rows)
    for metric in ("selected", "approved", "ready", "moved"):
        totals[metric] = sum(rec[metric] for key, rec in cases.items() if key != "F9")
    table(out / "cases.csv", list(cases.values()))
    dump(
        out / "report.json",
        {
            "cases": cases,
            "nine": totals,
            "reference": "recorded E commands",
            "wall_s": manifest.get("wall_s"),
            "sealed_manifest": sha(run / "manifest.json"),
        },
    )
    print(json.dumps(totals, indent=2), flush=True)
    check(
        not any(
            r[f]
            for r in cases.values()
            for f in (
                "bad_click",
                "bad_lock",
                "wrong_auth",
                "cross_auth",
                "missing_auth",
                "invalid_authorization",
            )
        ),
        "safety flags in scores/report.json",
    )


if __name__ == "__main__":
    p = ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--dry-run", required=True, action="store_true")
    p.add_argument("--run", type=Path, required=True)
    score(p.parse_args().run.resolve())
