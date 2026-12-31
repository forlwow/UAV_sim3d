"""Replay guardrails using a synthetic stereo frame. No model, GPU or aircraft needed."""

import base64
import json
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from sim3d.window_loop.scene import Scene
from sim3d.window_replay.compare import match, stats
from sim3d.window_replay.runner import capture_inputs, recordings, wait_for_retirement
from sim3d.window_replay.score import box_values, pack_boxes, project, score


def xyz(x, y, z):
    return {"x": x, "y": y, "z": z}


def pane(i, x):
    return {
        "id": i,
        "center": xyz(x, 0, 5),
        "normal": xyz(0, 0, -1),
        "corners": [xyz(x + u, v, 5) for u, v in ((-1, 1), (1, 1), (1, -1), (-1, -1))],
    }


class TestWindowReplay(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_invalid_invocation_never_creates_output(self):
        dest = self.root / "new"
        cmd = [
            sys.executable,
            "-B",
            "-m",
            "sim3d.window_replay",
            "--host",
            ".",
            "--plugin-dir",
            ".",
            "--recordings",
            ".",
            "--out",
            str(dest),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("--dry-run", proc.stderr)
        self.assertFalse(dest.exists())

    def test_worker_cleanup_is_bounded_and_checks_remaining_children(self):
        done = threading.Event()
        thread = threading.Thread(target=done.wait, daemon=True)
        thread.start()
        worker = SimpleNamespace(_proc=None, _retiring=[thread])
        try:
            with self.assertRaisesRegex(ValueError, "timed out"):
                wait_for_retirement(worker, timeout=0.01)
        finally:
            done.set()
        with patch("multiprocessing.active_children", return_value=[]):
            wait_for_retirement(worker)
        self.assertFalse(thread.is_alive())
        with (
            patch("multiprocessing.active_children", return_value=[object()]),
            self.assertRaisesRegex(ValueError, "still active"),
        ):
            wait_for_retirement(worker)

    def test_subset_and_duplicate_sources(self):
        def add(lane):
            src = self.root / lane / "run_j2" / "pred" / "J2.jsonl"
            src.parent.mkdir(parents=True)
            src.touch()
            return src

        first = add("lane1")
        self.assertEqual(recordings(self.root, ["J2"]), {"J2": first})
        with self.assertRaisesRegex(ValueError, "missing"):
            recordings(self.root, ["J2", "J4"])
        add("lane2")
        with self.assertRaisesRegex(ValueError, "duplicate"):
            recordings(self.root, ["J2"])

    def test_no_reuse_of_old_estimates_or_click_result(self):
        row = {
            "seq": 1,
            "index": 0,
            "keys": "",
            "sensors": {},
            "sampled_delay_ms": 200,
            "click": {"x": 1, "y": 2, "seq": 1, "accepted": True},
            "obs": {},
            "command": {},
            "raw_quad": [],
            "pane": 12,
        }
        filtered = capture_inputs(row)
        self.assertEqual(filtered["click"], {"x": 1, "y": 2, "seq": 1})
        self.assertFalse(set(filtered).intersection({"obs", "command", "raw_quad", "pane"}))

    def test_tampered_prediction_stops_before_scoring(self):
        (self.root / "manifest.json").write_text(json.dumps({"files": {"pred": "changed"}}))
        (self.root / "pred").write_text("modified")
        with self.assertRaisesRegex(ValueError, "changed replay"):
            score(self.root)
        self.assertFalse((self.root / "scores").exists())

    def test_match_is_one_to_one_despite_score_reordering_and_empty_frames(self):
        det = {"boxes": [[0, 0, 10, 10], [24, 0, 34, 10]], "scores": [0.9, 0.8]}
        a = box_values(det)
        b = np.frombuffer(base64.b64decode(pack_boxes(det)), dtype="<f4").reshape(-1, 5)
        np.testing.assert_array_equal(a, b)
        paired, removed, added = match(a, b[::-1])
        self.assertEqual((len(paired), removed, added), (2, 0, 0))
        self.assertEqual(stats(paired)["changed_rank"], 2)
        self.assertEqual(stats(paired)["edge_px_p100"], 0.0)
        self.assertEqual(match(a, b[:0]), ([], 2, 0))
        self.assertEqual(match(a, np.vstack([a, a[1]]))[2], 1)

    def test_neighbor_detection_and_center_error(self):
        scene = Scene(
            [pane(1, 0), pane(2, 3)], 1, {"fx": 100, "fy": 100, "cx": 100, "cy": 100, "baseline": 0.1}
        )
        pose = {"left": xyz(0, 0, 0), "right": xyz(0.1, 0, 0), "up": xyz(0, 1, 0), "forward": xyz(0, 0, 1)}
        q = [[80, 80], [120, 80], [120, 120], [80, 120]]
        row = {
            "seq": 1,
            "raw_quad": q,
            "right_quad": [[x - 2, y] for x, y in q],
            "lock_valid": False,
            "center_cam": [0, 0, 5.12],
            "normal_cam": [0, 0, -1],
        }
        result = project(scene, pose, row, {"seq": 1, "raw_quad": q})
        self.assertTrue(result["selected"] and result["left_complete"] and result["right_complete"])
        self.assertAlmostEqual(result["plane_cm"], 12.0)
        self.assertAlmostEqual(result["normal_deg"], 0.0)
        other = [[x + 60, y] for x, y in q]
        result = project(scene, pose, dict(row, raw_quad=other), {"seq": 1, "raw_quad": other})
        self.assertTrue(result["bad_click"])
        self.assertAlmostEqual(result["left_other_iou"], 1.0)
        self.assertAlmostEqual(result["left_iou"], 0.0)
