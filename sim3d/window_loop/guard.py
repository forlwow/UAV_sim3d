"""Independent, post-seal assertions for the sole non-fresh motion exception."""

from .truth import dot, norm, require, sub, vec


def guard(rows, i, config):
    r = rows[i]
    cmd = r["command"]
    stamp = cmd["anchor_t"]
    seq = cmd["anchor_seq"]

    def check(condition, msg):
        require(condition, "landmark_hold seq " + str(i + 1) + ": " + msg)

    check(
        0 < i
        and r["stage"] == "DOCKED"
        and rows[i - 1]["stage"] == "DOCKED"
        and r["reason"] == cmd["reason"] == "landmark_hold",
        "outside DOCKED",
    )
    check(
        cmd["stage"] == "maintain"
        and cmd["arrived"] is False
        and abs(cmd["yaw_rate"]) == 0.0
        and "hover_axes" not in cmd,
        "arrived, yaw or fresh vote",
    )
    check(
        r["lock_valid"] and not r["rechecking"] and r["lock_snapshot"] and r["dock_reference"],
        "unlocked / rechecking",
    )
    check(type(seq) is int and 0 < seq <= i, "unattributed exposure")
    check(not r["rejected"] and not r["auxiliary_seqs"], "rejected or auxiliary")
    if r["source_seq"] is not None:
        newest = rows[r["source_seq"] - 1]
        check(
            newest["via"] == "lost"
            and not (newest["obs"] or {}).get("seen")
            and newest["fit_reason"]
            not in ("current_view_conflict", "disparity_conflict", "slant_conflict", "stereo_line_conflict"),
            "source is not a clean gap",
        )
    check(
        r["via"] == "lost"
        or (r["via"] != "ambiguous" and r["raw_quad"] and r["fit_reason"] in ("fit", "collect")),
        "current image conflict",
    )
    m = r["landmark"]
    prev = rows[i - 1]
    previous = prev["landmark"]
    if "source_seq" in m:
        check(m["source_seq"] == seq and previous["source_seq"] == seq, "wrong independent landmark source")
    check(
        m["accepted"] == previous["accepted"]
        and r["lock_snapshot"] == prev["lock_snapshot"]
        and r["identity_snapshot"] == prev["identity_snapshot"],
        "self-renewal",
    )
    check(m["valid"] and m["trusted"] and m["docked"] and m["accepted"] > 0, "no trusted anchor")
    check(
        m["pose_confidence"] >= 0.65 and m["geometry_confidence"] >= 0.35 and m["identity_confidence"] >= 0.5,
        "insufficient support",
    )
    exposure = rows[seq - 1]
    check(
        abs(exposure["t"] - stamp) < 1e-8
        and abs(r["t"] - stamp - cmd["anchor_age_s"]) < 1e-8
        and abs(m["age_s"] - cmd["anchor_age_s"]) < 1e-8,
        "exposure age",
    )
    check(0.0 < r["t"] - stamp <= min(0.85, config["hover_prediction_s"]) + 1e-8, "stale landmark")
    check(
        exposure["via"] == "yolo"
        and exposure["raw_quad"]
        and exposure["fit_reason"] == "fit"
        and exposure["obs"]["seen"]
        and exposure["obs"]["z"] > config["safety_min_m"],
        "anchor not measured",
    )
    check(exposure["sampled_delay_ms"] != 800, "stale source exposure")
    used = next((x for x in rows[seq - 1 : i] if x["source_seq"] == seq), None)
    check(
        used is not None and used["landmark"]["accepted"] == m["accepted"] and used["lock_valid"],
        "no accepted receiver",
    )
    check(used["landmark"]["accepted"] > rows[used["seq"] - 2]["landmark"]["accepted"], "no new landmark")
    check(
        used["identity_snapshot"] and norm(sub(used["identity_snapshot"][2], cmd["anchor_normal"])) < 1e-7,
        "wrong anchor normal",
    )
    normal = vec(cmd["anchor_normal"])
    v = vec(cmd["v"])
    check(
        abs(norm(normal) - 1.0) < 1.0e-7
        and abs(dot(normal, v)) <= 1.0e-8
        and dot(r["lock_snapshot"][2], v) >= -1.0e-8,
        "forward component",
    )
    check(
        norm(v)
        <= min(0.06, config["hover_prediction_mps"], config["hover_speed_mps"], config["max_speed_mps"])
        + 1.0e-8,
        "speed cap",
    )
    check(r["sensors"]["pose_ok"] and norm(r["sensors"]["v"]) <= 0.20 + 1.0e-8, "bad pose / excessive speed")
    return seq
