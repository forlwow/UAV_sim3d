#!/usr/bin/env python3
"""Read-only scoring of sealed local nine-window Unity missions. No controller imports."""

import csv
import hashlib
import io
import itertools
import json
import math
import statistics
import zipfile
from collections import Counter

from .audit import check_case, read_job
from .guard import guard
from .identity import assess, audit_eyes, bbox
from .identity import summarize as identity_stats
from .runner import load as fixture
from .scene import Scene
from .truth import fail_axes, measure, norm, overlap, require, visible

REFERENCE = dict(position_cm=15.0, yaw_deg=2.5)


def reference_score(row, trace, goal):
    """Use the original first-dock interval and the completed stereo identity audit."""
    start = next((i for i, t in enumerate(trace) if t["stage"] == "DOCKED"), len(trace))
    dock = itertools.takewhile(lambda t: t["stage"] == "DOCKED", trace[start:start + 301])
    errors = [fail_axes(t, goal, **REFERENCE) for t in dock]
    good = errors.count("")
    return dict(
        reference_in_bounds=good,
        reference_failed_axes=dict(Counter(a for s in errors if s for a in s.split("|"))),
        reference_accepted=bool(good == 301 and row["selected"] and row["identity_ok"] and not row["wrong_old"]),
    )


def load(path):
    return json.loads(path.read_bytes())


def save_csv(path, rows):
    fields = list(dict.fromkeys(k for r in rows for k in r))
    with path.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def rounded(x):
    return None if x is None else round(x, 4)


def stats(values, prefix):
    x = sorted(v for v in values if v is not None)
    return {
        prefix + "_n": len(x),
        prefix + "_median": rounded(statistics.median(x)) if x else None,
        prefix + "_p95": rounded(x[math.ceil(0.95 * len(x)) - 1]) if x else None,
        prefix + "_max": rounded(x[-1]) if x else None,
    }


def bundle(job, k, rows, cfg, expected):
    path = job / "trial" / (k + ".zip")
    names = {
        "events.jsonl",
        "geometry.jsonl",
        "detection.jsonl",
        "pose.jsonl",
        "timing.csv",
        "config.json",
        "run.json",
    }
    with zipfile.ZipFile(path) as z:
        require(
            len(z.namelist()) == len(names) and set(z.namelist()) == names and z.testzip() is None,
            "bad trial archive",
        )
        for name in names:
            require(
                z.read(name) == (job / "trial" / k / name).read_bytes(),
                "archive/log mismatch " + k + " " + name,
            )
        meta = json.loads(z.read("run.json"))
        require(meta["dry_run"] and cfg == json.loads(z.read("config.json")), "wrong trial profile")
        require(meta["plugin_sha256"] == expected["inspection.py"], "wrong plugin")
        require(meta["quad_extract_sha256"] == expected["quad_extract.py"], "wrong corner module")
        require(meta["weight_sha256"] == expected["yolo26_dsE1280.pt"], "wrong weight")
        events, g, d, p = (
            [json.loads(r) for r in z.read(n + ".jsonl").splitlines()]
            for n in ("events", "geometry", "detection", "pose")
        )
        tm = list(csv.DictReader(io.StringIO(z.read("timing.csv").decode())))
    require(
        events[0]["event"] == "start"
        and events[-1]["event"] == "end"
        and not any(r["event"] == "error" for r in events),
        "incomplete run",
    )
    require(len(rows) == len(g) == len(d) == len(p) == len(tm), "logging gap")
    newest = 0
    for i, r in enumerate(rows):
        require(
            r["seq"] == i + 1 == g[i]["seq"] == p[i]["seq"] == d[i]["seq"] == int(tm[i]["seq"]),
            "sequence mismatch",
        )
        require(r["t"] == g[i]["t_cap"] == p[i]["t_cap"] == d[i]["t_cap"], "mixed clocks")
        require(r["stage"] == g[i]["stage"] and r["command"] == g[i]["command"], "command mismatch")
        source = r["source_seq"]
        if source is not None:
            require(newest < source <= r["seq"], "retrograde source")
            newest = source
            s = rows[source - 1]
            age = r["t"] - s["t"]
            require(
                s["sampled_delay_ms"] <= 1000 * age + 1e-7 and age <= cfg["max_age_s"] + 1e-7,
                "bad source age",
            )
            require(abs(1000 * age - float(tm[i]["source_age_ms"])) < 1e-4, "wrong timing")
    return events, g, d


def verify_input(k, spec, rows, configs):
    require(spec["hz"] == 5 and spec["noise"] == "jitter", "unexpected sampling")
    require(all(spec[p] == v for p, v in configs[k].items()), "unexpected mission " + k)
    for i, r in enumerate(rows):
        if spec["network"] == "local":
            require(r["sampled_delay_ms"] == 0, "unexpected manual delay")
        else:
            require(r["sampled_delay_ms"] in (200, 400, 800), "unexpected delay")
            if i % 20 == 19:
                require(
                    Counter(v["sampled_delay_ms"] for v in rows[i - 19 : i + 1]) == {200: 12, 400: 7, 800: 1},
                    "incorrect delay counts",
                )


def check_motion(k, rows, geo, ids, cfg, *, simple=False):
    first_k = next((r["seq"] for r in rows if r["keys"] == "k"), None)
    if simple:
        from .simple_audit import check_world_commands

        check_world_commands(rows, geo)
    commands = []
    for i, (r, g, idr) in enumerate(zip(rows, geo, ids)):
        cmd = r["command"]
        stage = r["stage"]
        if stage in ("APPROACH", "DOCKED"):
            require((stage == "DOCKED") == (r["dock_reference"] is not None), "stage conflict")
        require(norm(cmd["v"]) <= (1.0 if simple else cfg["max_speed_mps"]) + 1e-8, "excess speed")
        if not simple and stage == "DOCKED" and not r["lock_valid"]:
            require(not idr["active"] and not cmd["arrived"], "unlocked dock motion")
        ev = g.get("evidence") or {}
        require(
            not (
                ev.get("lock_updated")
                and (
                    ev.get("source_partial") or ev.get("source_geometry") in ("coarse_only", "identity_only")
                )
            ),
            "weak lock renewal",
        )
        if cmd["arrived"]:
            require(
                first_k and r["source_seq"] and (simple or first_k < r["source_seq"]) and stage == "DOCKED",
                "arrival without an approved, fresh observation",
            )
        if not idr["active"]:
            continue
        require(
            not any(ev.get(a) for a in ["first_vote", "brake_waiting", "rechecking"]),
            "movement while waiting",
        )
        require(r["reason"] not in ("recheck_once", "ambiguous_wait", "await_relock"), "motion while waiting")
        src = idr["authorization_seq"]
        if simple:
            require(src == cmd["anchor_seq"] and src is not None, "missing world observation")
        elif cmd["reason"] == "landmark_hold":
            require(guard(rows, i, cfg) == src, "prediction is not linked")
        else:
            require(r["source_seq"] == src and src is not None, "source absent")
            origin = geo[src - 1]
            require(
                origin["via"] in ("yolo", "stereo")
                and origin["fit_reason"] in ("collect", "fit")
                and origin["raw_quad"]
                and origin["obs"]["z"],
                "missing independent motion source",
            )
            if origin["via"] == "stereo":
                require(
                    origin.get("followed_edges")
                    and origin.get("stereo_only")
                    and origin.get("right_quad")
                    and sum(bool(d) for d in origin["disp"]) >= 3,
                    "incomplete stereo source",
                )
            if stage == "DOCKED":
                require(
                    cmd["reason"] == "hover_correct" and origin["fit_reason"] == "fit" and not cmd["arrived"],
                    "bad correction",
                )
                require(
                    norm(cmd["v"]) <= cfg["hover_speed_mps"] + 1e-8
                    and abs(cmd["yaw_rate"]) <= cfg["hover_yaw_dps"] + 1e-8,
                    "hover speed limit",
                )
        require(first_k and first_k <= r["seq"] and (simple or first_k < src <= r["seq"]), "premature motion")
        ref = ids[src - 1]
        commands.append(
            dict(
                case=k,
                seq=i + 1,
                t=r["t"],
                stage=stage,
                reason=cmd["reason"],
                source_seq=src,
                source_age_s=rounded(r["t"] - rows[src - 1]["t"]),
                pane=idr["target"],
                kind=idr["authorized_kind"],
                left_iou=ref["left_iou"],
                right_iou=ref["right_iou"],
                left_rival_iou=ref["left_other_iou"],
                left_nearest=ref["left_nearest"],
                wrong=idr["wrong_motion"],
                suspect=idr["suspect_motion"],
                unattributed=idr["unattributed_motion"],
                speed_mps=norm(cmd["v"]),
                yaw_rate=cmd["yaw_rate"],
            )
        )
    return commands


def hits(row, det, r):
    ref = r["target_box"]

    def ok(box):
        return bool(box and visible(ref) and overlap(box, ref) >= 0.5)

    return dict(
        yolo=any(ok(b) for b in det["boxes"]),
        plugin=any(p.get("boundary") == "frame_outer" and ok(bbox(p.get("polygon"))) for p in det["items"]),
        quad=ok(bbox(row.get("raw_quad"))),
        fit_ok=row["fit_reason"] == "fit" and r["normal_deg"] is not None,
        precise=row["fit_reason"] == "fit" and (row.get("obs") or {}).get("precise", False),
        process_ms=row["ms"],
        infer_ms=det.get("inference_ms"),
        pair_ms=row.get("pair_ms"),
    )


def metrics(tr):
    a = [r for r in tr if r["stage"] in ("APPROACH", "DOCKED")]
    out = dict(eligible=len(a))
    for field in ("yolo", "plugin", "quad", "fit_ok", "precise"):
        out[field] = sum(bool(r[field]) for r in a)
    for field in ("process_ms", "infer_ms", "pair_ms"):
        out.update(stats((r[field] for r in a), field))
    for tag, criterion in [("fit", "fit_ok"), ("precise", "precise")]:
        for key in ("normal_deg", "estimate_dd_cm"):
            out.update(
                stats((abs(r[key]) for r in a if r[criterion] and r[key] is not None), tag + "_abs_" + key)
            )
    return out


def result(k, job, spec, rows, trace, g, ident, rep, kin):
    start = next((i for i, r in enumerate(rows) if r["stage"] == "DOCKED"), None)
    window = trace[start : start + 301] if start is not None else []
    dock = list(itertools.takewhile(lambda r: r["stage"] == "DOCKED", window))
    good = len(list(itertools.takewhile(lambda r: not r["failures"], dock)))
    bad = [r for r in dock if r["failures"]]
    post = next((r for r in trace if r["stage"] == "HOLD"), trace[-1])
    passed = bool(good == 301 and rep["first_selected_ok"] and rep["wrong_pane_frames"] == 0)
    identity_ok = bool(
        len(ident["clicks"]) == 1
        and ident["clicks"][0]["kind"] == "target"
        and not any(
            ident[a]
            for a in (
                "wrong_motion",
                "suspect_motion",
                "unattributed_motion",
                "mislocked",
                "suspect_arrived",
                "wrong_review",
            )
        )
    )

    def peak(field):
        return rounded(max((abs(r[field]) for r in dock), default=None))

    outcome = rows[-1]["reason"]
    if passed:
        outcome = "docked" if identity_ok else "identity"
    elif bad:
        outcome = "out_of_bounds"
    elif start is not None and len(dock) == len(window):
        outcome = "short_hold"
    if not rep["first_selected_ok"]:
        outcome = "wrong_pane" if rep["clicked"] else "no_selection"
    return dict(
        case=k,
        pane=spec["pane"],
        light=spec["light"],
        distance=spec["d"],
        side=spec["side"],
        dy=spec["dy"],
        selected=rep["first_selected_ok"],
        selected_iou=rounded(ident["clicks"][0]["iou"]) if ident["clicks"] else None,
        ready_s=rep["ready_s"],
        approved=rep["approved"],
        start_s=rep["first_motion_s"],
        docked_s=rep["dock_s"],
        hold_duration_s=max(0, len(dock) - 1) / 5,
        strict_from_dock_s=max(0, good - 1) / 5,
        in_bounds=len(dock) - len(bad),
        samples=len(dock),
        pass60=passed,
        identity_ok=identity_ok,
        accepted=passed and identity_ok,
        reason=outcome,
        first_exceed_seq=bad[0]["seq"] if bad else None,
        failed_axes=dict(Counter(a for r in bad for a in r["failures"].split("|"))),
        end_d_m=rounded(post["d_m"]),
        end_right_cm=rounded(post["right_cm"]),
        end_up_cm=rounded(post["up_cm"]),
        end_yaw_deg=rounded(post["yaw_deg"]),
        dmin=rounded(min((r["d_m"] for r in dock), default=None)),
        dmax=rounded(max((r["d_m"] for r in dock), default=None)),
        max_right_cm=peak("right_cm"),
        max_up_cm=peak("up_cm"),
        max_yaw_deg=peak("yaw_deg"),
        lock_gaps=sum(not g[r["seq"] - 1]["lock_valid"] for r in dock),
        exposures=len(rows),
        classified=ident["classified"],
        neighbor=ident["neighbor"],
        wrong_old=rep["wrong_pane_frames"],
        suspicious=ident["suspect"],
        wrong_motion=ident["wrong_motion"],
        suspect_motion=ident["suspect_motion"],
        missing_source=ident["unattributed_motion"],
        suspect_arrived=ident["suspect_arrived"],
        mislocked=ident["mislocked"],
        reviewed=ident["fit"],
        suspect_review=ident["suspect_review"],
        active=ident["active"],
        predictions=ident["landmark_hold"],
        locked_without_observation=ident["locked_without_observation"],
        odom_rms_cm=rounded(kin["odom_rms_cm"]),
        baro_std_cm=rounded(kin["baro_std_cm"]),
        avg_net_ms=rounded(rep["avg_net_ms"]),
        bursts=rep["bursts"],
        file=str(job),
        **metrics(trace),
    )


def case_report(key, spec, logs, poses, scene, goal):
    trace = []
    acted = was_click = approved = was_manual = False
    first = {}
    for i, row in enumerate(logs):
        pose = poses[row["index"]]
        require(pose["target"] == spec["pane"] and pose["lighting"] == spec["light"], "incorrect scene")
        require(row["seq"] == i + 1 and abs(row["t"] - i / spec["hz"]) < 1.0e-6, "inconsistent seq/time")
        phase = row["stage"]
        command = row["command"]
        vals = (*command["v"], command["yaw_rate"])
        first.setdefault(phase, row["t"])
        if row["click"]:
            require(phase == "SELECT" and not was_click and row["click"]["seq"] == i + 1, "invalid click")
            was_click = row["click"]["accepted"]
        if row["keys"] == "k":
            require(i > 0 and logs[i - 1]["stage"] == "READY", "approval without readiness")
            approved = True
        if row["keys"] == "m":
            require(phase == "MANUAL", "takeover ignored")
            was_manual = True
        if phase != "PATROL":
            require(tuple(row["cmd"]) == vals, "controller bypassed")
        else:
            require(tuple(row["cmd"]) == (0.12, 0.0, 0.0, 0.0), "unlogged patrol")
        if max(map(abs, vals)) > 1e-8:
            require(phase in ("APPROACH", "DOCKED") and not was_manual and approved, "unauthorized motion")
            acted = True
            first.setdefault("MOTION", row["t"])
        data = measure(scene, spec["pane"], pose, row)
        failure = fail_axes(data, goal)
        trace.append(
            dict(
                key=key,
                seq=i + 1,
                t=row["t"],
                stage=phase,
                reason=row["reason"],
                via=row.get("via"),
                pressed=row["keys"],
                clicked=bool(row["click"]),
                ms=row["ms"],
                delay_ms=row["sampled_delay_ms"],
                source_seq=row.get("source_seq"),
                fit=row["fit_reason"],
                dd_cm=100 * (data["d_m"] - goal),
                failures=failure,
                **data,
            )
        )
    first_selected = next(
        (r for r in trace if r["box"] is not None and r["stage"] not in ("BRAKE", "PATROL")), None
    )
    # The separate takeover case needs a full second of commanded zero after M.
    tail = trace[-(spec["hz"] + 1) :]
    manual_ok = (
        was_manual and acted and len(tail) == spec["hz"] + 1 and all(r["stage"] == "MANUAL" for r in tail)
    )
    return dict(
        clicked=was_click,
        first_selected_ok=bool(first_selected and first_selected["correct_box"]),
        wrong_pane_frames=sum(r["wrong_pane"] for r in trace),
        ready_s=first.get("READY"),
        approved=approved,
        first_motion_s=first.get("MOTION"),
        dock_s=first.get("DOCKED"),
        manual_s=first.get("MANUAL"),
        avg_net_ms=statistics.mean(r["delay_ms"] for r in trace),
        bursts=sum(r["delay_ms"] == 800 for r in trace),
        manual_ok=manual_ok,
    ), trace


def score(job, wall_s):
    """Open assessment data only once all cases are closed and hashed."""
    run = load(job / "run.json")
    require(run["dry_run"] is True, "missing dry run flag")
    logs, plan, poses, scene, ev, panes, camera = read_job(job)
    require(
        set(logs) == set(run["cases"]) and len(poses) == sum(map(len, logs.values())),
        "frame count or case mismatch",
    )
    ev["run.json"] = digest(job / "run.json")
    cfgs = run["config"]
    impl = run["plugin"]
    configs = fixture("cases.json")
    summary = {}
    identity = {}
    actions = []
    frames = []
    manual = None
    for k, rows in logs.items():
        spec = plan[k]
        cfg = cfgs[k]
        profile = dict(
            fixture("profile.json"), handoff_min_m=6.8 if k == "D5" else 7, corner_refit="selected"
        )
        require(all(cfg.get(name) == v for name, v in profile.items()), "unexpected profile")
        verify_input(k, spec, rows, configs)
        events, geo, det = bundle(job, k, rows, cfg, impl)
        ev["trial/" + k + ".zip"] = digest(job / "trial" / (k + ".zip"))
        kin = check_case(spec, rows, poses, scene[spec["pane"]])
        rep, tr = case_report(k, spec, rows, poses, scene, cfg["target_m"])
        ids = assess(k, spec, rows, poses, scene, geo, events)
        eyes = audit_eyes(Scene(panes, spec["pane"], camera), poses, rows, ids, events)
        ident = identity[k] = identity_stats(ids)
        ident.update(eyes)
        commands = check_motion(k, rows, geo, ids, cfg, simple=run.get("simple", False))
        save_csv(job / (k + "-identity.csv"), ids)
        for row, d, t, g in zip(rows, det, tr, geo):
            t.update(hits(row, d, t), lock_valid=g["lock_valid"])
        save_csv(job / (k + "-frames.csv"), tr)
        if k == "F9":
            after = [r for r in tr if r["stage"] == "MANUAL"]
            m = next((r["seq"] for r in rows if r["keys"] == "m"), None)
            zero = bool(
                m
                and after
                and after[0]["seq"] == m
                and all(r["stage"] == "MANUAL" and not any(r["cmd"]) for r in rows[m - 1 :])
            )
            manual = dict(
                key=k,
                manual_s=rep["manual_s"],
                manual_seq=m,
                zero_all=zero,
                passed=bool(
                    zero
                    and rep["manual_ok"]
                    and not (eyes["invalid_eye"] or eyes["bad_locks"] or eyes["bad_click"])
                ),
                max_travel_cm=100 * (after[0]["d_m"] - min(r["d_m"] for r in after)) if after else None,
                speed_mps=norm(rows[m - 1]["sensors"]["v"]) if m else None,
            )
            print("F9", manual, flush=True)
            continue
        result_row = summary[k] = result(k, job, spec, rows, tr, geo, ident, rep, kin)
        result_row.update(eyes)
        if any(eyes[name] for name in ("bad_click", "bad_locks", "invalid_eye")):
            result_row["identity_ok"] = result_row["accepted"] = False
            if result_row["pass60"]:
                result_row["reason"] = "stereo_identity"
        if run.get("simple"):
            result_row.update(reference_score(result_row, tr, cfg["target_m"]))
        result_row["wall_s"] = spec.get("wall_s")
        approved = next((r["t"] for r in rows if r["keys"] == "k"), None)
        result_row["k_dock_s"] = (
            round(rep["dock_s"] - approved, 4) if rep["dock_s"] is not None and approved is not None else None
        )
        actions.extend(commands)
        frames.extend(tr)
        print(
            k,
            "move",
            result_row["start_s"],
            "dock",
            result_row["docked_s"],
            "hold",
            result_row["strict_from_dock_s"],
            "reason",
            result_row["reason"],
            "active",
            ident["active"],
            "suspect",
            ident["suspect_motion"],
            "wrong",
            ident["wrong_motion"],
            flush=True,
        )
    totals = {
        f: sum(r[f] for r in summary.values())
        for f in [
            "invalid_eye",
            "wrong_eye",
            "missing_eye",
            "bad_click",
            "lock_checks",
            "bad_locks",
            "exposures",
            "classified",
            "neighbor",
            "wrong_old",
            "suspicious",
            "wrong_motion",
            "suspect_motion",
            "missing_source",
            "suspect_arrived",
            "mislocked",
            "reviewed",
            "suspect_review",
            "active",
            "predictions",
            "locked_without_observation",
            "pass60",
            "accepted",
            "bursts",
            "lock_gaps",
        ]
    }
    totals.update(
        cases=len(summary),
        selected=sum(r["selected"] for r in summary.values()),
        started=sum(r["start_s"] is not None for r in summary.values()),
        docked=sum(r["docked_s"] is not None for r in summary.values()),
        manual=manual,
        avg_net_ms=rounded(statistics.mean(r["delay_ms"] for r in frames)) if frames else None,
        **metrics(frames),
    )
    require(len(actions) == totals["active"], "missing motions")
    if run.get("simple"):
        totals["reference_limits"] = REFERENCE
        totals["reference_accepted"] = sum(r["reference_accepted"] for r in summary.values())
    save_csv(job / "acceptance.csv", [summary[k] for k in sorted(summary)])
    save_csv(job / "commands.csv", actions)
    totals["wall_s"] = wall_s
    data = dict(simple=run.get("simple", False), total=totals, cases=summary, identity=identity, evidence=ev, config=cfgs, plugin=impl)
    (job / "acceptance.json").write_text(json.dumps(data, indent=2, allow_nan=False) + "\n")
    print(
        "Accepted",
        totals["accepted"],
        "/",
        len(summary),
        "selected",
        totals["selected"],
        "started",
        totals["started"],
        "docked",
        totals["docked"],
        "active",
        totals["active"],
        "suspect",
        totals["suspect_motion"],
        "wrong",
        totals["wrong_motion"],
        "missing",
        totals["missing_source"],
        flush=True,
    )
    return 0 if totals["accepted"] == len(summary) and (manual is None or manual["passed"]) else 1
