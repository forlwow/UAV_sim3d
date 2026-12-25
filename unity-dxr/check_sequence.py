"""Offline pixel and pose check for the 5 m, +15 degree, 40 cm composite reference."""
from pathlib import Path
import json
import sys

import cv2
import numpy as np

root = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "UAV_vision"))
from tools.window_seed.run_session import _manifest, _replay

rig, frames = _manifest(root / "clip/clip.json")
labels = json.loads((root / "evaluation/truth.json").read_text())
assert len(frames) == len(labels["frames"]) == 100
assert labels["target"]["id"] == 50
np.testing.assert_allclose(np.diff([f["t_cap"] for f in frames]), .1, atol=1e-9)
pose = np.array([f["T_WC"] for f in frames])
np.testing.assert_allclose(pose[-1,:3,3] - pose[0,:3,3], [0,-.4,0], atol=3e-6)


class Observer:
    def __init__(self):
        self.measured = []
        self.predicted = []

    def snapshot(self):
        return {"stage": "SCAN", "actions": []}

    def poll_recording(self):
        return False

    def push(self, left, right, seq, timestamp, checkpoint, T_WC):
        assert seq == len(self.measured)+1
        assert timestamp == frames[seq-1]["t_cap"]
        assert left.shape == right.shape == (540,960,3)
        # Known geometry of the two 60 mm mullions at the face of this bay.
        center = labels["target"]["center"]
        points = np.array([[center["z"]-.0525, -center["x"]+s*2.48/6, center["y"]]
                           for s in (1,-1)])
        camera = (points-T_WC[:3,3]) @ T_WC[:3,:3]
        predicted = []
        measured = []
        for side, img in enumerate([left, right]):
            u = rig.cx + rig.f*(camera[:,0]-side*rig.B)/camera[:,2]
            predicted.append(u)
            # The metal front has a blue tint. Estimate the centre from RGB,
            # using the prediction only to select a 19 pixel search interval.
            profile = img[211:309].mean(axis=0)
            score = np.minimum((profile[:,0]-profile[:,2]-11)/16, (profile[:,0]-60)/55)
            xs = []
            for x in u:
                indices = np.arange(round(x)-9,round(x)+10)
                weights = np.clip(score[indices], 0., 1.)
                assert weights.sum() > 5
                xs.append(np.average(indices, weights=weights))
            measured.append(xs)
        self.measured.append(measured)
        self.predicted.append(predicted)


observer = Observer()
list(_replay(observer, root / "clip/clip.json", frames, [0.]))
pred = np.array(observer.predicted)
actual = np.array(observer.measured)
assert pred.shape == actual.shape == (100,2,2)
position = np.abs(actual-pred)
disp = np.abs(np.diff(actual,axis=1)-np.diff(pred,axis=1))
print("100 pairs loaded by UAV_vision _manifest + _replay into offline observer, 10 Hz, 0.4 m")
for label, v in (("mullion x error px", position), ("disparity error px", disp)):
    print(label, "median, p95, max", np.round(np.percentile(v, [50,95,100]),3))
    assert np.percentile(v, 95) < 1
print("Measured disparity range px", np.round([np.min(-np.diff(actual,axis=1)), np.max(-np.diff(actual,axis=1))],3))
print("Measured shift px", np.round(actual[-1,0]-actual[0,0],3))
