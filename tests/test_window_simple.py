"""Opt-in simulation only. Set PYTHONPATH to the adjacent vision checkout for trial tests."""

from contextlib import redirect_stderr
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch

import cv2
import numpy as np

from deploy.window import client
from sim3d.window_loop.runner import load, start
from sim3d.window_loop.simple_audit import check_world_commands
from unity.linux.dynamic import CAMERA

try:
    from tools.window_seed.fpv import WindowSettings
except ModuleNotFoundError as exc:
    if exc.name not in ("tools", "tools.window_seed", "tools.window_seed.fpv"):
        raise
    WindowSettings = None


class TestClient(TestCase):
    def test_frozen_quad_contains_the_scripted_operator_aim(self):
        selections, cases = load("simple_clicks.json"), load("cases.json")
        self.assertEqual(set(selections), set(cases))
        for key, selection in selections.items():
            points = np.float32(selection["points"])
            with self.subTest(case=key):
                self.assertEqual(points.shape, (4, 2))
                self.assertGreater(cv2.pointPolygonTest(points, tuple(cases[key]["aim_px"]), False), 0)


    def test_only_closed_loop_accepts_simple(self):
        self.assertFalse(client.arguments(["closed-loop"]).simple)
        self.assertTrue(client.arguments(["closed-loop", "--simple"]).simple)
        with redirect_stderr(StringIO()):
            for args in (["replay", "--simple"], ["closed-loop", "--pick", "a.png"],
                         ["closed-loop", "--simple", "--cases", "D5,D7", "--pick", "a.png"]):
                with self.assertRaises(SystemExit):
                    client.arguments(args)

    def test_bind_one_left_image_and_cancel(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "J2" / "left" / "000006.png"
            path.parent.mkdir(parents=True)
            path.touch()
            with patch.object(client.subprocess, "check_output", return_value=b"null") as read:
                with self.assertRaisesRegex(ValueError, "cancelled"):
                    client.pick_frame(path, ["J2"])
                read.return_value = b"[[1,2],[3,2],[3,4],[1,4]]"
                self.assertEqual(client.pick_frame(path, ["J2"])["J2"]["seq"], 7)
                with self.assertRaisesRegex(ValueError, "fetched"):
                    client.pick_frame(path, ["J3"])


class EmptyDetector:
    def reset(self, *args):
        pass

    def detect(self, *args):
        return dict(boxes=[], scores=[], items=[])


@skipUnless(WindowSettings, "requires adjacent vision modules")
class TestTrial(TestCase):
    def setUp(self):
        from sim3d.window_loop.simple_trial import SimpleTrial

        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        camera = (*CAMERA["size"], CAMERA["fx"], CAMERA["cx"], CAMERA["cy"], CAMERA["baseline"])
        self.trial = SimpleTrial(camera, EmptyDetector(), WindowSettings(**load("profile.json")),
                                 Path(tmp.name) / "trial", dry_run=True)
        self.addCleanup(self.trial.log.close)
        self.plant = start(dict(load("cases.json")["D7"], noise="none"), CAMERA)
        self.left = np.full((540, 960, 3), 190, np.uint8)
        cv2.rectangle(self.left, (390, 160), (510, 360), (40, 40, 40), -1)
        self.right = np.roll(self.left, -6, axis=1)
        self.points = [[390, 160], [510, 160], [510, 360], [390, 360]]
        self.trial.mission.stage = "SELECT"
        self.rows = []
        self.tick()
        self.assertFalse(self.trial.select_points(self.points, 0))
        self.assertTrue(self.trial.select_points(self.points, 1))
        self.rows[-1]["click"] = dict(accepted=True)

    def tick(self, delay=0, *, key="", blank=False):
        seq = len(self.rows) + 1
        sensors = self.plant.sensors((seq - 1) / 5)
        right = np.zeros_like(self.right) if blank else self.right
        row = self.trial.step(self.left, right, sensors, seq, delay_s=delay, keys=key)
        cmd = row["command"]
        self.rows.append(dict(row, keys=key, click=None, sensors=sensors, cmd=[*cmd["v"], cmd["yaw_rate"]]))
        return row

    def test_expired_packets_cannot_authorize_k(self):
        for _ in range(6):
            row = self.tick(.8)
            self.assertIsNone(row["source_seq"])
            self.assertEqual(row["stage"], "OBSERVE")
            self.assertFalse(any(row["command"]["v"]))
        self.assertEqual(self.tick(.4)["stage"], "OBSERVE")
        self.tick(.8)
        row = self.tick(.8)
        self.assertEqual(row["stage"], "READY")
        self.assertEqual(row["age_ms"], 400)
        self.assertFalse(any(row["command"]["v"]))

    def test_missing_right_eye_braking_recovery_and_takeover(self):
        self.assertEqual(self.tick()["stage"], "READY")
        for i in range(7):
            row = self.tick(key="k" if i == 0 else "")
        src = row["source_seq"]
        for miss in range(1, 13):
            row = self.tick(blank=True)
            self.assertEqual(row["evidence"]["misses"], miss)
            self.assertEqual(row["command"]["anchor_seq"], src)
            self.assertEqual(row["lock_valid"], miss <= 5)
            self.assertAlmostEqual(np.linalg.norm(row["command"]["v"]), max(0, 1 - .16 * max(0, miss-5)))
        self.assertAlmostEqual(np.linalg.norm(self.tick()["command"]["v"]), .16)
        self.assertEqual(self.tick(key="m")["stage"], "MANUAL")
        for _ in range(10):
            self.assertFalse(any(self.tick()["command"]["v"]))
        check_world_commands(self.rows, self.rows)
        self.rows[src]["command"]["anchor_seq"] += 1
        with self.assertRaisesRegex(ValueError, "delivered"):
            check_world_commands(self.rows, self.rows)
