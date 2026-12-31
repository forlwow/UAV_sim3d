"""Validate a saved Linux render without requiring Vulkan or access to the GPU."""
from pathlib import Path
import argparse
import json
import cv2
import numpy as np


def vector(p):
    return np.array([p[k] for k in "xyz"])


def check(folder):
    report = json.loads((folder / "report.json").read_text())
    panes = json.loads((folder / "geometry.json").read_text())["panes"]
    if report["scene"] == "curtain":
        grid = json.loads((Path(__file__).resolve().parents[2] / "sim3d/curtain.json").read_text())
        expected = 4 * grid["floors"] * (grid["columns"] + grid["returns"])
    else:
        expected = 198
    if len(panes) != expected or not report["frames"]:
        raise ValueError("Incomplete scene")
    for p in panes:
        n = vector(p["normal"])
        c = np.array([vector(v) for v in p["corners"]])
        np.testing.assert_allclose(np.linalg.norm(n), 1, atol=1e-5)
        np.testing.assert_allclose((c - vector(p["center"])) @ n, 0, atol=1e-5)
    stereo = {}
    for frame in report["frames"]:
        img = cv2.imread(str(folder / frame["file"]), cv2.IMREAD_GRAYSCALE)
        if img is None or img.shape != (frame["height"], frame["width"]) or img.std() < 5:
            raise ValueError(frame["file"])
        times = frame["render_ms"]
        if len(times) != frame["repeats"] or not all(np.isfinite(t) and t > 0 for t in times):
            raise ValueError("Incomplete timings")
        if frame["calibrated"]:
            stereo.setdefault(frame["samples"], {})[frame["name"]] = (img, frame)
    print(report["scene"], len(panes), "panes,", len(report["frames"]), "frames")
    for spp, pair in stereo.items():
        if not {"left", "right"} <= pair.keys():
            continue
        (a, left), (b, right) = pair["left"], pair["right"]
        np.testing.assert_allclose(vector(right["eye"])-vector(left["eye"]), [.0608450062, 0, 0], atol=2e-7)
        np.testing.assert_allclose(left["focal"]*960, 838.91728, atol=.001)
        points = cv2.goodFeaturesToTrack(a, 1000, .025, 8)
        match, valid, _ = cv2.calcOpticalFlowPyrLK(a, b, points, None)
        delta = (points-match).reshape(-1, 2)[valid.ravel().astype(bool)]
        dx = np.median(delta[:, 0])
        dy = np.median(np.abs(delta[:, 1]))
        print(f"{spp} spp, {len(delta)} tracks, median dx {dx:.3f} px, median |dy| {dy:.3f} px")
        if len(delta) < 20 or not (dx > 0 and dy < 1):
            raise ValueError("Unexpected stereo alignment")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("folders", nargs="+", type=Path)
    for folder in parser.parse_args().folders:
        check(folder)
