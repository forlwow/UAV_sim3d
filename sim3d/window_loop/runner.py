"""Apply the frozen 5 Hz observer/vehicle protocol to newly rendered stereo pairs."""

import hashlib
import json
import time
from pathlib import Path

import cv2
import numpy as np

from .plant import Plant
from .scene import check

HERE = Path(__file__).resolve().parent
HZ = 5
SCAN = dict(v=[0.12, 0.0, 0.0], yaw_rate=0.0)


def load(name):
    return json.loads((HERE / name).read_bytes())


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def encode(obj):
    def encode_np(x):
        if isinstance(x, (np.generic, np.ndarray)):
            return x.tolist()
        raise TypeError(type(x))

    return json.dumps(obj, ensure_ascii=False, allow_nan=False, default=encode_np)


def start(case, k):
    vehicle = Plant(dict(case, hz=HZ), k)
    for speed in (vehicle.v, vehicle.speed, vehicle.vest):
        speed[0] += SCAN["v"][0]
    return vehicle


class Rig:
    """Only pixel data and intrinsics cross the renderer → trial boundary."""

    def __init__(self, job, renderer, k):
        self.job, self.renderer, self.k = job, renderer, k
        self.camera = (*k["size"], k["fx"], k["cx"], k["cy"], k["baseline"])
        self.index = 0

    def pair(self, vehicle, key, j):
        begin = time.monotonic()
        images = self.renderer.pair(vehicle.render(self.index))
        self.pair_ms = (time.monotonic() - begin) * 1000.0
        check(len(images) == 2, "incomplete pair")
        for side, image in zip(("left", "right"), images):
            check(image.shape == (540, 960, 3) and image.dtype == np.uint8, "unexpected format")
            folder = self.job / "inputs" / key / side
            if j == 0:
                folder.mkdir(parents=True)
            if not cv2.imwrite(str(folder / ("%06d.png" % j)), image, [cv2.IMWRITE_PNG_COMPRESSION, 1]):
                raise OSError(f"cannot save {key} {j} {side}")
        self.index += 1
        return images


def warmup(detector):
    meta = dict(
        v=1,
        task_id="offline-blank",
        attempt_id=0,
        calib_id="synthetic-blank",
        seq=1,
        t_cap=0.0,
        size=[960, 540],
        view="left_rect",
        four_corners=True,
        waypoint_id="offline",
        sector_index=0,
    )
    strict = detector.timeout_s
    check(strict == 2.0, "unexpected plugin timeout")
    try:
        detector.timeout_s = detector.startup_s
        detector.reset(meta["task_id"], meta["attempt_id"])
        detector.detect(np.zeros((540, 960, 3), dtype=np.uint8), meta)
    finally:
        detector.timeout_s = strict


def latencies(case, count):
    if case["network"] == "local":
        return [0.0] * count
    check(case["network"] == "net", "unknown delay model")
    rng = np.random.default_rng(case["seed"] + 4023)
    delays = []
    while len(delays) < count:
        delays += rng.permutation([0.2] * 12 + [0.4] * 7 + [0.8]).tolist()
    return delays


def run_episode(rig, key, case, detector, settings, Trial, limit, *, selection=None):
    vehicle = start(case, rig.k)
    latency = latencies(case, limit)
    clicked = approved = stopped = False
    end_at = first_motion = None
    index = rig.index
    path = rig.job / "pred" / (key + ".jsonl")
    keys = prev = ""
    with (
        Trial(rig.camera, detector, settings, rig.job / "trial" / key, dry_run=True) as trial,
        path.open("x") as out,
    ):
        for j in range(limit):
            t = j / HZ
            left, right = rig.pair(vehicle, key, j)
            sensor = vehicle.sensors(t)
            tic = time.monotonic()
            keys_in = keys
            state = trial.step(left, right, sensor, j + 1, delay_s=latency[j], keys=keys_in)
            processing_ms = 1000 * (time.monotonic() - tic)
            phase = state["stage"]
            command = state["command"]
            motion = [*command["v"], command["yaw_rate"]]
            # The only independent flight input is the simulated patrol segment.
            # From braking on, the plant executes the trial output unchanged.
            applied = SCAN if phase == "PATROL" else command
            if phase not in ("APPROACH", "DOCKED"):
                check(max(map(abs, motion)) == 0.0, (key, phase, motion))
            if max(map(abs, motion)) > 0 and first_motion is None:
                first_motion = j
            click = None
            keys = ""
            if phase == "SELECT" and not clicked and selection is not None:
                # Scripted operator input is bound to one frame, never to a scene ID or a truth mask.
                success = trial.select_points(selection["points"], selection["seq"])
                click = dict(selection, seq=state["seq"], accepted=bool(success),
                             left_sha256=hashlib.sha256(left.tobytes()).hexdigest())
                clicked = True
                if not success:
                    end_at = j + 2
            elif phase == "SELECT" and not clicked:
                x, y = case["aim_px"]
                # A scripted observer may wait for ONE identifiable outline at a fixed aim.
                # No reads of geometry, annotated masks or target id for the choice.
                choice = trial.preview_click(x, y, state["seq"]) if key.startswith("J") else None
                if not key.startswith("J") or (choice and choice["raw_quad"] is not None):
                    success = trial.click(x, y, state["seq"])
                    click = dict(x=x, y=y, seq=state["seq"], accepted=bool(success))
                    clicked = True
                    if not success:
                        end_at = j + 2
            if phase == "READY" and not approved:
                keys = "k"
                approved = True
            if case.get("takeover") and first_motion is not None and j >= first_motion + 6 and not stopped:
                keys = "m"
                stopped = True
            if (phase in ("DOCKED", "HOLD", "MANUAL", "FAULT") or command.get("arrived")) and end_at is None:
                end_at = j + (case.get("hold_s", 60) * HZ if phase == "DOCKED" else 10)
            # HOLD requires a new operator action; it cannot recover unattended.
            # Retain 2 s of braking telemetry. Never truncate active DOCKED hold.
            if phase == "HOLD":
                end_at = min(end_at, j + 10)
            if key.startswith("J") and (not clicked and j >= 25 or not approved and j >= 40):
                end_at = j
            if not key.startswith("J") and not approved and j >= 30:
                end_at = j
            detail = {
                k: state.get(k)
                for k in (
                    "stage",
                    "reason",
                    "box",
                    "obs",
                    "fit_reason",
                    "raw_quad",
                    "via",
                    "source_seq",
                    "corner_source",
                    "right_quad",
                    "auxiliary_seqs",
                    "center_cam",
                    "normal_cam",
                    "boxes",
                    "scores",
                    "plane_m",
                    "age_ms",
                    "rejected",
                )
            }
            # Passive, post-command snapshots used only in the post-seal wrong-pane audit.
            guide = trial.mission.control
            control = getattr(guide, "control", None)
            detail.update(
                {
                    k: state.get(k)
                    for k in (
                        "evidence",
                        "landmark",
                        "lock_valid",
                        "lock_age_s",
                        "identity_age_s",
                        "visible_age_s",
                        "source_via",
                    )
                }
            )
            detail.update(
                lock_snapshot=getattr(control, "lock", None),
                identity_snapshot=getattr(control, "identity", None),
                dock_reference=getattr(control, "dock_reference", None),
                rechecking=getattr(guide, "rechecking", False),
            )
            if selection is not None and state["command"].get("anchor_seq") is not None:
                evidence = state["evidence"]
                snapshot = (evidence["source_t"], evidence["center"], evidence["normal"])
                detail.update(lock_snapshot=snapshot, identity_snapshot=snapshot,
                              dock_reference=evidence["goal"] if phase == "DOCKED" else None)
            obs = state.get("obs") or {}
            if obs.get("center") is not None and obs.get("normal") is not None:
                rot = np.asarray(sensor["R"])
                detail.update(
                    center_cam=(np.asarray(obs["center"]) - sensor["p"]) @ rot,
                    normal_cam=np.asarray(obs["normal"]) @ rot,
                )
            row = dict(
                detail,
                seq=j + 1,
                index=index + j,
                t=t,
                keys=keys_in,
                click=click,
                sensors=sensor,
                sampled_delay_ms=round(latency[j] * 1000),
                ms=processing_ms,
                pair_ms=rig.pair_ms,
                command=command,
                cmd=[*applied["v"], applied["yaw_rate"]],
            )
            out.write(encode(row) + "\n")
            out.flush()
            if phase != prev or keys_in or click or j % 10 == 0:
                print(
                    key,
                    j + 1,
                    phase,
                    state.get("reason"),
                    state.get("fit_reason"),
                    click,
                    keys_in,
                    np.round(row["cmd"], 2),
                    flush=True,
                )
            prev = phase
            if end_at is not None and j >= end_at:
                break
            vehicle.advance(t, applied)
    path.with_suffix(".jsonl.sha256").write_text(digest(path) + "  " + path.name + "\n")
    return dict(case, offset=index, hz=HZ, samples=j + 1)
