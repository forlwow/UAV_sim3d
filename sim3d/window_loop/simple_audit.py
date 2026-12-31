"""Post-seal check of exactly which exposure, goal and ramp authorized each 5 Hz command."""

import math

from .truth import norm, require, scale, sub


def check_world_commands(rows, geo):
    clicked = approved = manual = False
    src = received = None
    prev = [0.0] * 3
    for r, g in zip(rows, geo):
        seq = r["seq"]
        if r["click"] and r["click"]["accepted"]:
            clicked = seq
            continue
        if not clicked:
            continue
        if r["keys"] == "k":
            approved = True
        if r["keys"] == "m":
            manual = True
        cmd = r["command"]
        if manual:
            require(r["stage"] == "MANUAL" and not any(r["cmd"]), "post-takeover command")
            continue
        packet = r["source_seq"]
        if packet and geo[packet - 1]["obs"]:
            origin = geo[packet - 1]
            require(packet > clicked and origin["fit_reason"] == "fit" and origin["raw_quad"]
                    and origin["right_quad"] and len(origin["disp"]) == 4, "invalid stereo source")
            src, received = packet, seq
        if not approved:
            require(not any(r["cmd"]) and not cmd["arrived"], "motion before K")
            continue
        require(src is not None and src == cmd["anchor_seq"], "not the last delivered world source")
        missing = seq - received
        ev = r["evidence"]
        require(ev["misses"] == missing and ev["source_t"] == rows[src-1]["t"], "wrong loss clock")
        require(r["lock_valid"] == (missing <= 5), "wrong continuation window")
        require(abs(norm(ev["normal"]) - 1) < 1e-7
                and norm(sub(sub(ev["goal"], ev["center"]), scale(4.0, ev["normal"]))) < 1e-7,
                "incorrect 4 m target")
        reason = "world_brake" if missing > 5 else "world_predict" if missing else "world_track"
        require(cmd["reason"] == reason, "incorrect control source")
        delta = sub(ev["goal"], r["sensors"]["p"])
        desired = scale(min(1.0, 1.0 / max(norm(delta), 1e-12)), delta) if missing <= 5 else [0.0] * 3
        step = sub(desired, prev)
        limit = min(1.0, 0.16 / max(norm(step), 1e-12))
        require(math.dist(sub(cmd["v"], prev), scale(limit, step)) < 1e-7, "wrong speed or ramp")
        require(abs(cmd["yaw_rate"]) <= 20.0 and (missing <= 5 or cmd["yaw_rate"] == 0), "bad yaw")
        prev = cmd["v"]
