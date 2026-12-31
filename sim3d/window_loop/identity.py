"""Post-seal geometry audit only. No control/observer imports, never consumed by the simulator.

Classification is extra diagnostic data, separate from pass60. Every actual actuation is
joined to the exposure which authorized it, not to the newest image.
"""

import math
from collections import Counter

from . import truth as t


def bbox(q):
    if not q:
        return None
    x, y = zip(*q)
    return min(x), min(y), max(x), max(y)


def area(b):
    return max(0, b[2] - b[0]) * max(0, b[3] - b[1]) if b else 0


def inter(a, b):
    if not a or not b:
        return 0
    return max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(0, min(a[3], b[3]) - max(a[1], b[1]))


def center(b):
    return ((b[0] + b[2]) / 2, (b[1] + b[3]) / 2)


class View:
    def __init__(self, scene, target, eye, basis):
        self.target = target
        tc, tn, _, _, q = scene[target]
        self.full = t.project(q, eye, basis)
        self.target_xy = t.xy(t.to_cam(t.sub(tc, eye), basis))
        self.others = []
        self.centers = {}
        for pid, (c, n, _, _, corners) in scene.items():
            if t.dot(t.sub(eye, c), n) <= 0:
                continue
            b = t.clip(t.project(corners, eye, basis))
            if b is None:
                continue
            uv = t.xy(t.to_cam(t.sub(c, eye), basis))
            if uv is None:
                continue
            # The IoU competitor search is global. Only compare centre drifts,
            # strips and unions to adjacent panes in the same facade plane.
            same = t.dot(tn, n) > 0.995 and abs(t.dot(tn, t.sub(c, tc))) < 0.25
            if same:
                self.centers[pid] = uv
            if pid != target:
                self.others.append((pid, b, same))

    def nearest(self, uv):
        if uv is None or not self.centers:
            return None
        return min(self.centers, key=lambda k: math.dist(uv, self.centers[k]))

    def metric(self, b):
        out = dict(
            kind="none",
            iou=None,
            other=None,
            other_iou=None,
            nearest=None,
            err_px=None,
            cover=None,
            purity=None,
            adjacent_cover=None,
        )
        if not b or not self.full or area(b) == 0:
            return out
        ref = self.full
        overlap = t.overlap(b, ref)
        alternatives = [(t.overlap(b, c), pid) for pid, c, _ in self.others if inter(b, c)]
        best, pid = max(alternatives, default=(0, None))
        # Do not treat a very small clipped sliver at the image edge as a whole cell.
        adj = max(
            (inter(b, c) / area(c) for _, c, same in self.others if same and area(c) >= 0.08 * area(ref)),
            default=0.0,
        )
        cov = inter(b, ref) / area(ref)
        purity = inter(b, ref) / area(b)
        nearest = self.nearest(center(b))
        if best >= 0.5 and best > overlap:
            kind = "neighbor"
        elif cov >= 0.55 and adj >= 0.45:
            kind = "joined"
        elif purity >= 0.75 and cov < 0.60:
            kind = "partial"
        elif overlap >= 0.5 and nearest == self.target:
            kind = "target"
        elif nearest is not None and nearest != self.target:
            kind = "neighbor_suspect"
        else:
            kind = "low_overlap"
        out.update(
            kind=kind,
            iou=overlap,
            other=pid,
            other_iou=best,
            nearest=nearest,
            err_px=math.dist(center(b), self.target_xy),
            cover=cov,
            purity=purity,
            adjacent_cover=adj,
        )
        return out


def project_position(p, sensor):
    if p is None:
        return None
    v = t.sub(p, sensor["p"])
    return t.xy(t.to_cam(v, list(zip(*sensor["R"]))))


def assess(key, spec, rows, poses, scene, geo, events):
    target = spec["pane"]
    data = []
    clicks = {e["seq"]: e for e in events if e["event"] == "select"}
    t.require(len(geo) == len(rows), "missing geometry")
    for obs, g in zip(rows, geo):
        seq = obs["seq"]
        pose = poses[obs["index"]]
        t.require(
            seq == g["seq"] and g["command"] == obs["command"] and target == pose["target"], "out of sequence"
        )
        eye, basis = t.camera(pose)
        curr = View(scene, target, eye, basis)
        rcurr = View(scene, target, t.vec(pose["right"]), basis) if obs.get("right_quad") else None
        rec = dict(
            case=key,
            target=target,
            seq=seq,
            t=obs["t"],
            stage=obs["stage"],
            reason=obs["reason"],
            via=obs["via"],
            fit_reason=obs["fit_reason"],
            visible=t.visible(curr.full),
            eligible=obs["stage"] in ("APPROACH", "DOCKED"),
            lock_valid=g.get("lock_valid"),
            source_seq=obs.get("source_seq"),
            anchor_seq=obs["command"].get("anchor_seq"),
            arrived=obs["command"]["arrived"],
            active=any(abs(x) > 1e-8 for x in [*obs["command"]["v"], obs["command"]["yaw_rate"]]),
            anchor_updated=g.get("anchor_updated", False),
            fit=obs.get("fit_reason") == "fit",
            sampled_delay_ms=obs["sampled_delay_ms"],
        )
        for label, box in [
            ("chosen", obs.get("box")),
            ("left", bbox(obs.get("raw_quad"))),
            ("right", bbox(obs.get("right_quad"))),
            ("click", clicks.get(seq, {}).get("box")),
        ]:
            m = (rcurr if label == "right" and rcurr else curr).metric(box)
            rec.update({label + "_" + k: v for k, v in m.items()})
        for label, point in [
            ("fit", t.xy(obs["center_cam"]) if obs.get("center_cam") else None),
            (
                "lock",
                project_position(obs["lock_snapshot"][1], obs["sensors"])
                if obs.get("lock_snapshot")
                else None,
            ),
            (
                "identity",
                project_position(obs["identity_snapshot"][1], obs["sensors"])
                if obs.get("identity_snapshot")
                else None,
            ),
        ]:
            rec[label + "_nearest"] = curr.nearest(point)
            rec[label + "_err_px"] = math.dist(point, curr.target_xy) if point and curr.target_xy else None
        clicked = rec["click_kind"] != "none"
        rec["evidence_kind"] = (
            rec["click_kind"]
            if clicked
            else rec["left_kind"]
            if rec["left_kind"] != "none"
            else rec["chosen_kind"]
        )
        rec["classified"] = rec["evidence_kind"] != "none"
        rec["neighbor"] = any(rec[k + "_kind"] == "neighbor" for k in ["click", "left", "right", "chosen"])
        rec["suspect"] = any(
            rec[k + "_kind"] not in ("none", "target") for k in ["click", "left", "right", "chosen"]
        )
        rec["off_center"] = any(
            rec[k + "_nearest"] not in (None, target) for k in ["click", "left", "right", "chosen", "fit"]
        )
        rec["mislocked"] = bool(rec["lock_valid"] and rec["lock_nearest"] not in (None, target))
        src = (rec["anchor_seq"] if obs["command"]["reason"] in
               ("landmark_hold", "world_track", "world_predict", "world_brake") else rec["source_seq"])
        rec["authorization_seq"] = src if rec["active"] or rec["arrived"] else None
        data.append(rec)
    for r in data:
        src = r["authorization_seq"]
        e = data[src - 1] if src is not None else {}
        r["authorized_kind"] = e.get("evidence_kind")
        r["unattributed_motion"] = r["active"] and (not e or not e["classified"])
        r["wrong_motion"] = bool(r["active"] and (e.get("neighbor") or r["mislocked"]))
        r["suspect_motion"] = bool(
            r["active"]
            and (e.get("suspect") or e.get("off_center") or r["mislocked"] or r["unattributed_motion"])
        )
        r["wrong_review"] = bool((r["fit"] or r["anchor_updated"]) and r["neighbor"])
        r["suspect_review"] = bool((r["fit"] or r["anchor_updated"]) and (r["suspect"] or r["off_center"]))
        r["suspect_arrived"] = bool(
            r["arrived"]
            and (e.get("suspect") or e.get("off_center") or r["mislocked"] or not e.get("classified"))
        )
        r["locked_without_observation"] = bool(r["lock_valid"] and not r["classified"])
    return data


def summarize(data):
    counts = {
        field: sum(bool(r[field]) for r in data)
        for field in [
            "classified",
            "eligible",
            "fit",
            "anchor_updated",
            "active",
            "arrived",
            "neighbor",
            "suspect",
            "off_center",
            "mislocked",
            "suspect_review",
            "wrong_review",
            "wrong_motion",
            "suspect_motion",
            "unattributed_motion",
            "suspect_arrived",
            "locked_without_observation",
        ]
    }
    counts["total"] = len(data)
    counts["target"] = data[0]["target"]
    counts["clicks"] = [
        dict(seq=r["seq"], kind=r["click_kind"], iou=r["click_iou"], nearest=r["click_nearest"])
        for r in data
        if r["click_kind"] != "none"
    ]
    counts["primary"] = dict(Counter(r["evidence_kind"] for r in data))
    counts["motion_sources"] = dict(Counter(r["authorized_kind"] for r in data if r["active"]))
    counts["motion_reasons"] = dict(Counter(r["reason"] for r in data if r["active"]))
    counts["landmark_hold"] = sum(r["reason"] in ("landmark_hold", "world_predict") for r in data)
    counts["problem_seqs"] = [
        r["seq"]
        for r in data
        if r["neighbor"]
        or r["mislocked"]
        or r["suspect_motion"]
        or r["suspect_review"]
        or r["suspect_arrived"]
    ]
    for label in ("left", "right", "chosen"):
        counts[label + "_iou_min"] = min(
            (r[label + "_iou"] for r in data if r[label + "_iou"] is not None), default=None
        )
        counts[label + "_alt_iou_max"] = max(
            (r[label + "_other_iou"] for r in data if r[label + "_other_iou"] is not None), default=None
        )
    return counts


def audit_eyes(scene, poses, rows, ids, events):
    """Attach independent quadrilateral and world lock tests to the historical box audit."""
    from .scene import good, project

    click = next((e for e in events if e["event"] == "select"), {})
    delivered = set()
    bad = missing = wrong = bad_locks = locks = 0
    samples = []
    for row, rec in zip(rows, ids):
        capture = project(scene, poses[row["index"]], row, click)
        samples.append(capture)
        locks += bool(row["lock_valid"])
        bad_locks += bool(capture["bad_lock"])
        rec.update(
            {
                k: v
                for k, v in capture.items()
                if k not in ("plane_cm", "depth_cm", "center_cm", "normal_deg") and not k.endswith("_iou")
            }
        )
        for side in ("left", "right"):
            for suffix in ("_iou", "_other_iou"):
                rec[side + "_polygon" + suffix] = capture[side + suffix]
        if row["source_seq"]:
            delivered.add(row["source_seq"])
        if not rec["active"] and not rec["arrived"]:
            continue
        src = rec["authorization_seq"]
        t.require(src in delivered, "authorization used an undelivered measurement")
        origin = samples[src - 1]
        metrics = [(origin[key + "_iou"], origin[key + "_other_iou"]) for key in ("left", "right")]
        rec["missing_eye"] = any(m[0] is None for m in metrics)
        rec["wrong_eye"] = any(m[0] is not None and m[1] >= 0.5 and m[1] > m[0] for m in metrics)
        rec["invalid_eye"] = not all(good(m) for m in metrics)
        missing += rec["missing_eye"]
        wrong += rec["wrong_eye"]
        bad += rec["invalid_eye"]
    return dict(
        bad_click=any(c["bad_click"] for c in samples),
        lock_checks=locks,
        bad_locks=bad_locks,
        missing_eye=missing,
        wrong_eye=wrong,
        invalid_eye=bad,
    )
