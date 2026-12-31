"""Standalone sensor-to-command tests. No renderer, detector, or world estimator."""

import unittest

import numpy as np

from sim3d.window_loop.plant import Plant
from sim3d.window_loop.runner import load
from sim3d.window_loop.simple_motion import SmoothMotion


class WindowMotion(unittest.TestCase):
    def setUp(self):
        self.motion = SmoothMotion()
        self.sensor = dict(p=[0.0, 0.0, 0.0], yaw=0.0, dt=0.2, pose_ok=True)

    def test_vector_slew_includes_3d_turns_reversal_and_braking(self):
        previous = np.zeros(3)
        targets = 8 * [[3, 4, 5]] + 12 * [[-3, -4, -5]] + 8 * [[0, 2, 0]] + 8 * [None]
        for i, target in enumerate(targets):
            cmd = self.motion.step(self.sensor, target, [1, 1, 8])
            v = np.array(cmd["v"])
            self.assertLessEqual(np.linalg.norm(v - previous), 0.16 + 1e-12)
            self.assertLessEqual(np.linalg.norm(v), 1.0 + 1e-12)
            if i < 8:
                np.testing.assert_allclose(v, np.array(target) / np.sqrt(50) * min(1, (i + 1) * 0.16))
            previous = v
        self.assertEqual(cmd, dict(v=[0, 0, 0], yaw_rate=0))

    def test_near_goal_uses_current_camera_position_and_elapsed_step(self):
        self.sensor.update(dt=0.1, p=[1, 0, 2])
        self.assertAlmostEqual(self.motion.step(self.sensor, [1, 0, 3], [1, 0, 7])["v"][2], 0.08)
        self.sensor["p"][2] = 2.96
        self.assertAlmostEqual(self.motion.step(self.sensor, [1, 0, 3], [1, 0, 7])["v"][2], 0.04)

    def test_yaw_uses_window_center_wraps_and_saturates(self):
        for bearing, yaw, expected in [(179, -179, -2), (-179, 179, 2), (60, 0, 20), (-120, 0, -20)]:
            a = np.radians(bearing)
            self.sensor["yaw"] = yaw
            cmd = self.motion.step(self.sensor, [0, 0, 0], [np.sin(a), 1, np.cos(a)])
            self.assertAlmostEqual(cmd["yaw_rate"], expected)
            self.assertEqual(cmd["v"], [0, 0, 0])

    def test_loss_and_recovery_during_braking(self):
        for _ in range(7):
            self.motion.step(self.sensor, [0, 0, 4], [1, 0, 8])
        for i, (goal, center) in enumerate([(None, None), ([0, 0, 4], None), (None, [1, 0, 8])]):
            cmd = self.motion.step(self.sensor, goal, center)
            self.assertAlmostEqual(cmd["v"][2], 1 - (i + 1) * 0.16)
            self.assertEqual(cmd["yaw_rate"], 0)
        cmd = self.motion.step(self.sensor, [0, 0, 4], [1, 0, 8])
        self.assertAlmostEqual(cmd["v"][2], 0.68)
        self.sensor["pose_ok"] = False
        cmd = self.motion.step(self.sensor, [0, 0, 4], [1, 0, 8])
        self.assertAlmostEqual(cmd["v"][2], 0.52)
        self.assertEqual(cmd["yaw_rate"], 0)

    def test_plant_straight_and_oblique_converge_and_hold(self):
        for center, angle in [([-.03, 0, 8], 0), ([2.4, .6, 8], 18)]:
            motion = SmoothMotion()
            plant = Plant(dict(hz=5, d=8, dy=0, side=0, noise="none", seed=0), dict(baseline=.06))
            goal = center - 4 * np.array([np.sin(np.radians(angle)), 0, np.cos(np.radians(angle))])
            for i in range(351):
                s = plant.sensors(i / 5)
                cmd = motion.step(s, goal, center)
                if i >= 50:  # 301 samples over 60 s.
                    self.assertLess(np.linalg.norm(goal - s["p"]), .01)
                    self.assertLess(np.linalg.norm(s["v"]), .01)
                    self.assertAlmostEqual(s["yaw"], angle, delta=.05)
                plant.advance(i / 5, cmd)

    def test_plant_brakes_to_rest_and_restarts_when_target_returns(self):
        plant = Plant(dict(hz=5, d=8, dy=0, side=0, noise="none", seed=0), dict(baseline=.06))
        goal = np.array([-.03, 0, 4])
        center = np.array([-.03, 0, 8])
        for i in range(61):
            s = plant.sensors(i / 5)
            if 10 <= i < 20:
                cmd = self.motion.step(s, None, None)
                self.assertAlmostEqual(cmd["v"][2], max(0, 1 - .16 * (i - 9)))
            else:
                cmd = self.motion.step(s, goal, center)
            if i == 20:
                self.assertLess(np.linalg.norm(s["v"]), .01)
                self.assertAlmostEqual(cmd["v"][2], .16)
            plant.advance(i / 5, cmd)
        self.assertLess(np.linalg.norm(goal - s["p"]), .01)

    def test_f9_takeover_clears_velocity_despite_visible_target(self):
        case = load("cases.json")["F9"]
        self.assertTrue(case["takeover"])
        plant = Plant(dict(case, hz=5), dict(baseline=.06))
        for i in range(18):
            # runner schedules the key after tick 6 for application on tick 7.
            s = plant.sensors(i / 5)
            cmd = self.motion.step(s, [0, 0, 4], [1, 0, 8], stop=i >= 7)
            if i == 6:
                self.assertGreater(np.linalg.norm(cmd["v"]), .99)
            if i >= 7:
                self.assertEqual(cmd, dict(v=[0, 0, 0], yaw_rate=0))
            plant.advance(i / 5, cmd)
        restarted = self.motion.step(plant.sensors(18 / 5), [0, 0, 4], [1, 0, 8])
        self.assertAlmostEqual(np.linalg.norm(restarted["v"]), .16)
