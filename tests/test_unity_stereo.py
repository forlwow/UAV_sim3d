import itertools
import unittest

import numpy as np

from sim3d.unity_stereo import CAMERA, GRID, WORLD, identity, normalize, pose_row


def xyz(v):
    return dict(zip("xyz", v))


class Stereo(unittest.TestCase):
    def test_requested_grid(self):
        cases = list(itertools.product(*GRID.values()))
        self.assertEqual(len(cases), 2520)
        for values in cases:
            p = normalize(dict(zip(GRID, values)))
            self.assertEqual(p["frames"], 100)
            self.assertTrue(0 <= p["transmission"] <= 1)

    def test_validation(self):
        for bad in [{"target": 3}, {"window": "../.."}, {"lighting": None},
                    {"angle_deg": 46}, {"travel_m": .41}, {"distance_m": 2},
                    {"distance_m": float("nan")}, {"frames": True}, {"frames": 101},
                    {"transmission": 1.1}, {"denoise": 1}, {"spp": 0},
                    {"frames": 1, "travel_m": .4}, []]:
            with self.assertRaises(ValueError):
                normalize(bad)
        self.assertEqual(identity(normalize({})), identity(normalize({"distance_m": 5.0})))
        self.assertNotEqual(identity(normalize({})), identity(normalize({"angle_deg": 45})))

    def test_world_and_projection(self):
        pane = dict(center=xyz([0, 0, 0]), normal=xyz([0, 0, -1]),
                    corners=[xyz([x, y, 0]) for x, y in [(-1, 1), (1, 1), (1, -1), (-1, -1)]])
        for angle in GRID["angle_deg"]:
            p = normalize(dict(angle_deg=angle, travel_m=.4))
            a = np.deg2rad(angle)
            fwd = np.array([-np.sin(a), 0, np.cos(a)])
            x_axis = np.array([np.cos(a), 0, np.sin(a)])
            for i, move in [(0, -.2), (99, .2)]:
                mid = np.array([5*np.tan(a)+move, 0., -5])
                row = dict(left=xyz(mid - CAMERA["baseline"]*.5*x_axis),
                           right=xyz(mid + CAMERA["baseline"]*.5*x_axis),
                           up=xyz([0, 1, 0]), forward=xyz(fwd), index=i, samples=32,
                           leftFree=25, rightFree=25)
                frame, label = pose_row(p, pane, row, i)
                pose = np.array(frame["T_WC"])
                left = np.array(label["left_px"])
                right = np.array(label["right_px"])
                np.testing.assert_allclose(left[:, 1], right[:, 1], atol=1e-8)
                depth = CAMERA["fx"] * CAMERA["baseline"] / (left[:, 0]-right[:, 0])
                xyz_camera = np.column_stack(((left - [CAMERA["cx"], CAMERA["cy"]]) *
                                               depth[:, None] / CAMERA["fx"], depth))
                self.assertAlmostEqual(label["displacement_m"], move)
                expected = np.array([list(v.values()) for v in pane["corners"]]) @ WORLD.T
                np.testing.assert_allclose(xyz_camera @ pose[:3,:3].T + pose[:3,3], expected, atol=1e-8)
                row["right"] = row["left"]
                with self.assertRaises(AssertionError):
                    pose_row(p, pane, row, i)
