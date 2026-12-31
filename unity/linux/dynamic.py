"""Persistent, sensor-only stereo renderer for offline window approach experiments.

The scene and score metadata stay on the simulation side of the interface. Only
the two rectified images and CAMERA are intended for the perception process.
"""
import argparse
from contextlib import ExitStack
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time

import cv2
import numpy as np

from .prepare import HERE, xyz

CAMERA = dict(size=[960, 540], fx=838.91728, fy=838.91728, cx=449.5506325,
              cy=258.5774918, baseline=.0608450062, doffs=0)
# Sun direction is opposite the HDRP directional light. The environment turn,
# exposure, cloud and warmth controls are approximations for Daylight.compute.
LIGHTS = {
    "day": ((-.84, .91, -.72), 230 / 360, 1., .15, .3),
    "overcast": ((-.84, .91, -.72), 211 / 360, .86, .95, .0),
    "low_sun": ((.87, .19, -.73), 272 / 360, 1.04, .03, .85),
}


def vector(v):
    return np.array([v[k] for k in "xyz"], dtype=float)


def unit(v):
    norm = np.linalg.norm(v)
    if not np.isfinite(norm) or norm < 1e-8:
        raise ValueError("Degenerate stereo basis")
    return v / norm


def capture(step, panes, samples):
    """Port of StereoLoop.cs. Unity Euler angles apply Z, X, then Y."""
    target = step["target"]
    if (type(target) is not int or not 0 <= target < len(panes) or
            step.get("stop") or step["lighting"] not in LIGHTS or
            not (.05 < step["d"] < 100 and abs(step["x"]) < 100 and abs(step["y"]) < 100
                 and abs(step["yaw"]) < 720 and abs(step["pitch"]) < 360 and abs(step["roll"]) < 360)):
        raise ValueError("Invalid stereo step")
    pane = panes[target]
    normal = unit(vector(pane["normal"]))
    tangent = unit(vector(pane["corners"][1]) - vector(pane["corners"][0]))
    middle = (vector(pane["center"]) + step["d"] * normal + step["x"] * tangent
              + np.array([0., step["y"], 0.]))
    right = unit(np.cross([0., 1., 0.], -normal))
    base = np.column_stack([right, np.cross(-normal, right), -normal])
    angles = np.radians([step[k] for k in ("yaw", "pitch", "roll")])
    a, b, c = np.cos(angles)
    x, y, z = np.sin(angles)
    rot = (base @ [[a, 0, x], [0, 1, 0], [-x, 0, a]]
           @ [[1, 0, 0], [0, b, -y], [0, y, b]]
           @ [[c, -z, 0], [z, c, 0], [0, 0, 1]])
    half = rot[:, 0] * (.5 * CAMERA["baseline"])
    return dict(left=xyz(middle-half), right=xyz(middle+half), forward=xyz(rot[:, 2]),
                up=xyz(rot[:, 1]), index=step["index"], target=target, samples=samples,
                lighting=step["lighting"], leftFree=None, rightFree=None)


def request(pose, eye):
    sun, spin, exposure, overcast, warm = LIGHTS[pose["lighting"]]
    values = [*CAMERA["size"], pose["samples"], 1, *vector(pose[eye]),
              *vector(pose["forward"]), *unit(np.array(sun)), CAMERA["fx"]/960,
              spin, exposure, .62, overcast, warm, 1, *vector(pose["up"])]
    if not np.isfinite(values).all():
        raise ValueError("Non-finite camera")
    return (" ".join(map(str, values)) + "\n").encode("ascii")


def catalog(raw):
    """The DXR ID counts panes, while compute shader IDs count all primitives."""
    panes = raw["panes"]
    if len(panes) != 198 or not np.allclose(vector(panes[48]["center"]), [-1.55, 8.55, 0], atol=1e-5):
        raise ValueError("Expected the 198-pane residence with closed casement 48")
    for i, pane in enumerate(panes):
        pane["id"] = i
    return raw


class StereoRenderer:
    def __init__(self, job, *, spp=4, dry_run=False):
        if dry_run is not True or type(spp) is not int or not 1 <= spp <= 1024:
            raise ValueError("Offline --dry-run and integer spp required")
        self.job = Path(job).resolve()
        self.spp = spp
        self.index = 0

    def __enter__(self):
        self.job.mkdir(parents=True, exist_ok=True)
        for name in ("camera.json", "geometry.json", "poses.jsonl", "render.done", "vulkan.jsonl"):
            if (self.job / name).exists():
                raise FileExistsError(self.job / name)
        started = time.perf_counter()
        with ExitStack() as stack:
            work = Path(stack.enter_context(tempfile.TemporaryDirectory(dir=self.job)))
            subprocess.run([sys.executable, "-B", HERE / "prepare_stereo.py", "--dry-run"],
                           cwd=work, stdout=sys.stderr, check=True, timeout=180)
            geometry = catalog(json.loads((work / "geometry.json").read_text()))
            self.panes = geometry["panes"]
            for name, obj in (("camera", CAMERA), ("geometry", geometry)):
                with (self.job / (name+".json")).open("x") as f:
                    json.dump(obj, f, allow_nan=False)
            self.poses = stack.enter_context((self.job / "poses.jsonl").open("x"))
            self.times = stack.enter_context((self.job / "vulkan.jsonl").open("x"))
            binary = (work / "binary.path").read_text()
            self.proc = subprocess.Popen([binary, "16384", "--stereo"], cwd=work,
                                         stdin=subprocess.PIPE, stdout=subprocess.PIPE)
            stack.callback(self._close)
            line = self.proc.stdout.readline().decode().strip()
            if not line.startswith("device "):
                raise RuntimeError("No discrete Vulkan device")
            self.gpu = line[7:]
            self.prepare_s = time.perf_counter() - started
            self.stack = stack.pop_all()
        return self

    def _close(self):
        try:
            self.proc.stdin.close()
            self.proc.stdout.close()
            self.proc.wait(timeout=10)
        finally:
            if self.proc.poll() is None:
                self.proc.kill()
                self.proc.wait()

    def __exit__(self, typ, value, traceback):
        self.stack.close()
        if typ is None:
            if self.proc.returncode or not self.index:
                raise RuntimeError("Incomplete Vulkan render")
            with (self.job / "render.done").open("x") as f:
                f.write(str(self.index))

    def _eye(self, pose, eye, index):
        self.proc.stdin.write(request(pose, eye))
        self.proc.stdin.flush()
        stream = self.proc.stdout
        line = stream.readline()
        if index == 0 and line.startswith(b"warmup "):
            line = stream.readline()
        if not line.startswith(f"render {index} ".encode("ascii")):
            raise RuntimeError(f"Vulkan eye {index} missing: {line!r}")
        ms = float(line.split()[2])
        packed = stream.read(960*540*3)
        if len(packed) != 960*540*3 or not (0 < ms < float("inf")):
            raise RuntimeError("Incomplete stereo frame")
        bgr = np.frombuffer(packed, dtype=np.uint8).reshape(540, 960, 3).copy()
        if cv2.meanStdDev(bgr)[1].max() < 5:
            raise ValueError("Blank stereo frame")
        return bgr, ms

    def pair(self, step):
        if step["index"] != self.index:
            raise ValueError(f"Expected stereo step {self.index}")
        started = time.perf_counter()
        pose = capture(step, self.panes, self.spp)
        left, l_ms = self._eye(pose, "left", 2*self.index)
        right, r_ms = self._eye(pose, "right", 2*self.index+1)
        timing = dict(index=self.index, gpu=self.gpu, prepare_s=self.prepare_s, left_ms=l_ms,
                      right_ms=r_ms, pair_ms=(time.perf_counter()-started)*1000)
        for file, row in ((self.poses, pose), (self.times, timing)):
            print(json.dumps(row, allow_nan=False), file=file, flush=True)
        self.index += 1
        return left, right


def main():
    parser = argparse.ArgumentParser(description="Offline dynamic stereo smoke test")
    parser.add_argument("--dry-run", action="store_true", required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=False)
    with StereoRenderer(args.out, dry_run=args.dry_run) as r:
        for i, lighting in enumerate(("low_sun", "day", "overcast")):
            step = dict(index=i, target=58, x=8*np.tan(np.radians(25)), y=.35, d=8,
                        yaw=-23.8, pitch=.5, roll=2*i-2, lighting=lighting)
            pair = r.pair(step)
            for eye, image in zip(("left", "right"), pair):
                if not cv2.imwrite(str(args.out / f"{i}-{eye}.png"), image):
                    raise OSError("Cannot write stereo image")
            a, b = (cv2.cvtColor(im, cv2.COLOR_BGR2GRAY) for im in pair)
            p = cv2.goodFeaturesToTrack(a, 1000, .025, 8)
            q, valid, _ = cv2.calcOpticalFlowPyrLK(a, b, p, None)
            delta = (p-q).reshape(-1, 2)[valid.ravel().astype(bool)]
            dx, dy = np.median(delta[:, 0]), np.median(np.abs(delta[:, 1]))
            if len(delta) < 20 or not (dx > 0 and dy < 1):
                raise ValueError("Unexpected stereo alignment")
            print(r.gpu, lighting, len(delta), "tracks, median dx/|dy| px", dx, dy)


if __name__ == "__main__":
    main()
