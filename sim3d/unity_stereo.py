"""On-demand calibrated Unity HDRP captures. Keep evaluation data outside clip/."""
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import time

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
PROJECT = Path(os.getenv("DXR_PROJECT", "/mnt/e/Unity/Project/UAVGlassDXR"))
RUNS = ROOT / "runs" / "unity-stereo"
TARGETS = {"ordinary": 74, "open": 48, "composite": 50, "small": 53, "corner": 58}
LIGHTS = {"normal": .62, "glare": .35, "dark": .10, "interior": .90}
CAMERA = dict(size=[960, 540], fx=838.91728, fy=838.91728, cx=449.5506325,
              cy=258.5774918, baseline=.0608450062, doffs=0)
DEFAULTS = dict(window="composite", distance_m=5, angle_deg=0, travel_m=0,
                lighting="normal", frames=100, spp=32, denoise=True)
GRID = dict(distance_m=[3, 4, 5, 6, 8, 10], angle_deg=[-45, -30, -15, 0, 15, 30, 45],
            travel_m=[0, .2, .4], window=list(TARGETS), lighting=list(LIGHTS))
# Left-handed Unity xyz to right-handed world (forward, left, up).
WORLD = np.array([[0, 0, 1], [-1, 0, 0], [0, 1, 0]], float)


def normalize(body):
    if not isinstance(body, dict) or set(body) - (set(DEFAULTS) | {"transmission"}):
        raise ValueError("expected JSON object with only documented fields")
    p = {**DEFAULTS, **body}
    for name, options in (("window", TARGETS), ("lighting", LIGHTS)):
        if not isinstance(p[name], str) or p[name] not in options:
            raise ValueError(f"{name} must be one of {list(options)}")
    p.setdefault("transmission", LIGHTS[p["lighting"]])
    for key, lo, hi in [("distance_m", 3, 10), ("angle_deg", -45, 45),
                        ("travel_m", -.4, .4), ("transmission", 0, 1)]:
        value = p[key]
        if type(value) not in (float, int) or not lo <= value <= hi:
            raise ValueError(f"{key} must be in [{lo}, {hi}]")
        p[key] = float(value) or 0.
    for key, limit in (("frames", 100), ("spp", 384)):
        if type(p[key]) is not int or not 1 <= p[key] <= limit:
            raise ValueError(f"{key} must be an integer in [1, {limit}]")
    if type(p["denoise"]) is not bool or (p["frames"] == 1 and p["travel_m"]):
        raise ValueError("denoise must be boolean and a single pair requires travel_m=0")
    return p


def identity(p):
    digest = hashlib.sha256(json.dumps(p, sort_keys=True).encode())
    for file in [Path(__file__), *sorted((ROOT / "unity-dxr/Assets/Editor").glob("*.cs")),
                 ROOT / "unity-dxr/Packages/manifest.json"]:
        digest.update(file.read_bytes())
    return digest.hexdigest()[:24]


def request(p):
    return dict(p, target=TARGETS[p["window"]], fx=CAMERA["fx"], fy=CAMERA["fy"],
                cx=CAMERA["cx"], cy=CAMERA["cy"], baseline_m=CAMERA["baseline"])


def save(file, data):
    tmp = file.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    tmp.replace(file)


def xyz(p):
    return np.array([p[a] for a in "xyz"], float)


def pose_row(p, pane, row, i):
    """Validate the actual Unity rig against the requested plane and trajectory."""
    left, right, up, fwd = (xyz(row[k]) for k in ("left", "right", "up", "forward"))
    basis = np.column_stack([np.cross(up, fwd), -up, fwd])
    pose = np.eye(4)
    pose[:3, :3], pose[:3, 3] = WORLD @ basis, WORLD @ left
    np.testing.assert_allclose(basis.T @ basis, np.eye(3), atol=3e-6)
    np.testing.assert_allclose(np.linalg.det(pose[:3, :3]), 1, atol=3e-6)
    np.testing.assert_allclose(right-left, CAMERA["baseline"] * basis[:, 0], atol=3e-6)
    corners = np.stack([xyz(c) for c in pane["corners"]])
    normal, center = xyz(pane["normal"]), xyz(pane["center"])
    tangent = corners[1] - corners[0]
    tangent /= np.linalg.norm(tangent)
    offset = p["distance_m"] * (normal + tangent * math.tan(math.radians(p["angle_deg"])))
    move = p["travel_m"] * (i / (p["frames"]-1) - .5) if p["frames"] > 1 else 0.
    np.testing.assert_allclose((left+right)*.5-center, offset + move*tangent, atol=1e-5)
    np.testing.assert_allclose(fwd, -offset/np.linalg.norm(offset), atol=2e-6)
    if row["index"] != i or row["samples"] != p["spp"]:
        raise ValueError("unexpected pair or sample count")
    capture = dict(seq=i+1, t_cap=1+i/10, left=f"left/{i:06}.png", right=f"right/{i:06}.png",
                   T_WC=pose.tolist())
    truth = dict(seq=i+1, t_cap=capture["t_cap"], displacement_m=move,
                 normal_camera=(normal @ basis).tolist(),
                 center_camera_m=((center-left) @ basis).tolist(),
                 left_distance_m=float((left-center) @ normal),
                 right_distance_m=float((right-center) @ normal))
    for side, eye in (("left", left), ("right", right)):
        points = (corners-eye) @ basis
        if np.min(points[:, 2]) <= 0:
            raise ValueError("pane behind camera")
        uv = points[:, :2] / points[:, 2:] * CAMERA["fx"] + [CAMERA["cx"], CAMERA["cy"]]
        truth[side + "_px"] = uv.tolist()
        truth[side + "_in_frame"] = bool(((uv >= 0) & (uv < CAMERA["size"])).all())
        truth[side + "_free_rays"] = row[side + "Free"]
    return capture, truth


def collect(src, dest, p):
    log = (src / "editor.log").read_text(errors="replace")
    if ("Direct3D12 DXR True" not in log or "STUDY sky reflection face 2048" not in log or
            f'STUDY stereo complete {p["frames"]} pairs {p["spp"]} spp' not in log or
            "Application.Shutdown.CleanupEngine" not in log):
        raise ValueError("Unity did not confirm HDRP/DXR capture")
    rows = [json.loads(line) for line in (src / "poses.jsonl").read_text().splitlines()]
    if len(rows) != p["frames"]:
        raise ValueError("incomplete sequence")
    geom = json.loads((src / "geometry.json").read_text())
    pane = geom["panes"][TARGETS[p["window"]]]
    clip = dest / "clip"
    metadata = dest / "evaluation"
    metadata.mkdir(parents=True, exist_ok=True)
    for side in ("left", "right"):
        (clip / side).mkdir(parents=True, exist_ok=True)
    frames, truth = [], []
    for i, row in enumerate(rows):
        capture, label = pose_row(p, pane, row, i)
        images = []
        for side in ("left", "right"):
            name = capture[side]
            shutil.copyfile(src / name, clip / name)
            image = cv2.imread(str(clip / name))
            if image is None or image.shape != (540, 960, 3) or image.std() < 2:
                raise ValueError(f"invalid frame {name}")
            images.append(image)
        if np.array_equal(*images):
            raise ValueError("identical left and right frames")
        frames.append(capture)
        truth.append(label)
    for name in ("geometry.json", "poses.jsonl", "request.json"):
        shutil.copyfile(src / name, metadata / name)
    save(metadata / "truth.json", dict(target=pane, frames=truth, unity_to_world=WORLD.tolist()))
    (dest / "render.log").write_text("".join(line+"\n" for line in log.splitlines()
                                              if line.startswith(("STUDY ", "Exiting batchmode", "Exiting without"))))
    save(clip / "clip.json", dict(camera=CAMERA, frames=frames))
    return dict(manifest=str(clip / "clip.json"), truth=str(metadata / "truth.json"),
                pairs=len(frames), hz=10, min_free_rays=min(min(t["left_free_rays"],t["right_free_rays"]) for t in truth))


def stage(key):
    return PROJECT / "Output" / "Sequences" / key


def generate(key, p):
    dest, src = RUNS / key, stage(key)
    dest.mkdir(exist_ok=True, parents=True)
    src.mkdir(exist_ok=True, parents=True)
    save(src / "request.json", request(p))
    start = time.monotonic()
    with (dest / "launcher.log").open("w") as log:
        subprocess.run([str(ROOT / "unity-dxr/render.sh"), "--sequence", key, str(p["spp"])],
                       cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, check=True)
    result = collect(src, dest, p)
    result["elapsed_s"] = round(time.monotonic()-start, 2)
    # Remove only the temporary copies this job created after validation.
    for side in ("left", "right"):
        for i in range(p["frames"]):
            (src / side / f"{i:06}.png").unlink(missing_ok=True)
    return result
