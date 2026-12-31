"""Independent verification of Unity poses and command integration."""

import json
import math
import statistics

from .truth import (
    BASELINE,
    CX,
    CY,
    FX,
    FY,
    HEIGHT,
    WIDTH,
    camera,
    dot,
    norm,
    pane_basis,
    require,
    scale,
    sealed,
    sha,
    sub,
    vec,
)


def read_job(job):
    evidence = {}
    # Require an intact, completely sealed set before reading plan or assessment-only fields.
    logs = sealed(job, evidence)

    def read(name):
        data = (job / name).read_bytes()
        evidence[name] = sha(data)
        return data

    plan = json.loads(read("plan.json"))
    require(set(plan) == set(logs), "plan and sealed logs disagree")
    geometries = json.loads(read("geometry.json"))["panes"]
    scene = {p["id"]: pane_basis(p) for p in geometries}
    require(len(scene) == len(geometries), "duplicate pane ID")
    poses = [json.loads(line) for line in read("poses.jsonl").splitlines()]
    require(all(r["index"] == i for i, r in enumerate(poses)), "disordered Unity indices")
    require(
        int(read("render.done")) == len(poses) and not (job / "render.failed").exists(),
        "renderer missing completion or failed",
    )
    k = json.loads(read("camera.json"))
    ref = dict(fx=FX, fy=FY, cx=CX, cy=CY, baseline=BASELINE, size=[WIDTH, HEIGHT], doffs=0)
    require(all(k.get(f) == v for f, v in ref.items()), "wrong camera calibration")
    require(all(v["samples"] == 4 for v in poses), "per-frame ray sample mismatch")
    require(set(scene) == set(range(198)) and scene[48][1][2] < -0.99999, "unexpected house or open pane 48")
    return logs, plan, poses, scene, evidence, geometries, k


AMPLITUDE = (0.022, 0.028, 0.018, 0.48, 0.80, 0.92)
OMEGA = (2.62, 2.18, 2.99, 3.3, 4.1, 3.7)
TOL = (8e-6, 8e-6, 8e-6, 8e-5, 8e-5, 8e-5)


def local(v, yaw):
    a = math.radians(yaw)
    co, si = math.cos(a), math.sin(a)
    return co * v[0] - si * v[2], v[1], si * v[0] + co * v[2]


def physical(spec, record, pane):
    center, normal, across, up, _ = pane
    left, (right_axis, down, fwd) = camera(record)
    right = vec(record["right"])
    mid = [(a + b) / 2 for a, b in zip(left, right)]
    yaw0 = -spec["side"] + spec.get("yaw_offset", 1.2)
    x0 = spec["d"] * math.tan(math.radians(spec["side"]))

    def displacement(point):
        v = sub(point, center)
        return local((dot(v, across) - x0, dot(v, up) - spec["dy"], spec["d"] - dot(v, normal)), yaw0)

    yaw = math.degrees(math.atan2(dot(fwd, across), -dot(fwd, normal))) - yaw0
    pitch = math.degrees(math.asin(-dot(fwd, up)))
    roll = math.degrees(math.atan2(dot(right_axis, up), -dot(down, up)))
    return displacement(mid), displacement(left), (yaw, pitch, roll)


def servo(hz, commands):
    """A command logged at i acts between captures i and i+1, never at i."""
    p, v, low = [0.0] * 3, [0.12, 0.0, 0.0], [0.0] * 3
    yaw = pitch = roll = rate = 0.0
    dt = 0.1 / hz
    for item in commands:
        yield (*p, yaw, pitch, roll), norm(v)
        cmd = vec(item["cmd"], 4)
        require(norm(cmd[:3]) <= 1.30001 and abs(cmd[-1]) <= 20.00001, "command limit exceeded")
        for _ in range(10):
            delta = sub(cmd[:3], v)
            accel = scale(min(1 / 0.26, 1.45 / max(norm(delta), 1e-12)), delta)
            for j in range(3):
                previous_v = v[j]
                v[j] += dt * accel[j]
                p[j] += 0.5 * dt * (previous_v + v[j])
                low[j] += (accel[j] - low[j]) * (dt / 0.21)
            rate += (cmd[3] - rate) * (dt / 0.15)
            yaw += rate * dt
        ax, _, az = local(low, yaw)
        pitch = math.degrees(math.atan(az / 9.81))
        roll = math.degrees(math.atan(-ax / 9.81))


def verify_wave(values, amplitude, omega, hz, tol):
    """Unknown phase. Use the first two samples only, then predict every subsequent one."""
    require(max(map(abs, values)) <= amplitude + tol, "oscillation exceeds expected bound")
    if not amplitude or len(values) < 3:
        return max(map(abs, values)) if not amplitude else None
    step = omega / hz
    a = values[0]
    b = (values[1] - a * math.cos(step)) / math.sin(step)
    require(abs(math.hypot(a, b) - amplitude) <= 4 * tol, "incorrect oscillation amplitude")
    error = max(abs(v - a * math.cos(step * i) - b * math.sin(step * i)) for i, v in enumerate(values))
    require(error < 6 * tol, "rendered motion does not follow previous commands")
    return error


def rms(samples):
    return math.sqrt(statistics.mean(v * v for v in samples)) if samples else None


def check_case(spec, logs, poses, pane):
    xyza, odom, ody, baro, yaw_err, speeds = [], [], [], [], [], []
    indices = spec.get("indices", range(spec["offset"], spec["offset"] + spec["samples"]))
    require(len(logs) == len(indices) and len(logs) > 0, "bad motion count")
    require(spec["noise"] in ("clean", "jitter"), "unknown noise model")
    for seq, (idx, row, integrated) in enumerate(zip(indices, logs, servo(spec["hz"], logs)), 1):
        require(poses[idx]["index"] == idx == row["index"] and row["seq"] == seq, "bad motion index")
        actual, eye, euler = physical(spec, poses[idx], pane)
        expected, speed = integrated
        age = max(0.0, (seq - 1) / spec["hz"] - 20.0)
        imposed = tuple(spec.get("bias", [0.0] * 4)) + (0.0, 0.0)
        xyza.append(sub(sub((*actual, *euler), expected), scale(age, imposed)))
        speeds.append(speed)
        obs = row.get("sensors") or row["obs"]
        require(abs(row["t"] - obs["t"]) <= 1e-8, "sensor timestamp mismatch")
        err = sub(vec(obs["p"]), eye)
        odom.append(norm(err) * 100)
        ody.append(err[1] * 100)
        baro.append((obs["baro"] - actual[1]) * 100)
        yaw_err.append(obs["yaw"] - euler[0])
    jitter = spec["noise"] == "jitter"
    wave_errors = [
        verify_wave(values, a if jitter else 0.0, w, spec["hz"], tol)
        for values, a, w, tol in zip(zip(*xyza), AMPLITUDE, OMEGA, TOL)
    ]
    if jitter and len(logs) >= 5:
        require(
            rms(odom) > 0.001 and statistics.pstdev(baro) > 0.001 and rms(yaw_err) > 0.001,
            "jitter case has perfect sensors",
        )
    if not jitter:
        require(
            max(odom) < 0.001 and max(map(abs, baro)) < 0.001 and max(map(abs, yaw_err)) < 0.0001,
            "unexpected perturbation in clean case",
        )
    return dict(
        n=len(logs),
        noise=spec["noise"],
        residual_m_deg=wave_errors,
        odom_rms_cm=rms(odom),
        odom_y_rms_cm=rms(ody),
        odom_max_cm=max(odom),
        baro_bias_cm=statistics.mean(baro),
        baro_std_cm=statistics.pstdev(baro),
        attitude_yaw_rms_deg=rms(yaw_err),
        end_servo_speed_mps=speeds[-1],
        end_servo_tail5_max_mps=max(speeds[-5:]),
    )
