"""Independent checks of the single-window 5 Hz memory. No vision or controller required."""

import unittest

import numpy as np

from sim3d.window_loop.simple_world import WorldTarget


def sample(i, **changes):
    return dict(dict(seq=i, t=i / 5, center=[0, 0, 8], normal=[0, 0, 2]), **changes)


class WorldTargetTests(unittest.TestCase):
    def setUp(self):
        self.world = WorldTarget()
        self.eye = [0, 0, 0]

    def tick(self, i, observation=None):
        return self.world.step(i, i / 5, self.eye, observation)

    def test_uninitialized(self):
        world = self.tick(6)
        self.assertFalse(world.active)
        self.assertIsNone(world.source_seq)
        self.assertIsNone(world.goal)
        self.assertEqual(world.misses, 0)

    def test_outward_and_normalized_from_either_side(self):
        for side in (-1, 1):
            self.eye = [8 + 2 * side, 0, 0]
            self.world = WorldTarget()
            obs = sample(3, center=[8, 0, 0], normal=[-3, 0, 0])
            w = self.tick(4, obs)
            obs["center"][0] = 10
            np.testing.assert_allclose(w.center, [8, 0, 0])
            np.testing.assert_allclose(w.normal, [side, 0, 0])
            np.testing.assert_allclose(w.goal, [8 + 4 * side, 0, 0])

    def test_incremental_correction_exceeds_three_degrees_without_flip(self):
        w = self.tick(1, sample(1))
        for i in range(2, 13):
            a = np.deg2rad(8)
            normal = np.array([np.sin(a), 0, -np.cos(a)])
            self.tick(i, sample(i, center=[1, 0, 8], normal=normal * (-1) ** i))
            self.assertAlmostEqual(np.linalg.norm(w.normal), 1)
            self.assertAlmostEqual(np.linalg.norm(w.goal - w.center), 4)
            self.assertEqual(w.source_seq, i)
            if i == 2:
                np.testing.assert_allclose(w.center, [.2, 0, 8])
                n = .2 * normal + [0, 0, -.8]
                np.testing.assert_allclose(w.normal, n / np.linalg.norm(n))
        self.assertGreater(np.rad2deg(np.arcsin(w.normal[0])), 7)

    def test_grace_from_delivery_including_out_of_order_and_recovery(self):
        w = self.tick(9, sample(5))
        for i, late in enumerate((None, sample(3), sample(5), sample(4, t=1.2), sample(6, t=1)), 1):
            self.tick(i + 9, late)
            self.assertEqual(w.misses, i)
            self.assertTrue(w.active)
            self.assertEqual((w.source_seq, w.source_t), (5, 1))
        self.tick(15)
        self.assertFalse(w.active)
        self.assertEqual(w.misses, 6)
        np.testing.assert_allclose(w.goal, [0, 0, 4])
        self.tick(16, sample(15, center=[0, 1, 8]))
        self.assertTrue(w.active)
        self.assertEqual(w.misses, 0)
        np.testing.assert_allclose(w.goal, [0, .2, 4])

    def test_duplicate_control_tick_does_not_update_or_extend_grace(self):
        w = self.tick(2, sample(1))
        self.tick(2, sample(2))
        self.tick(1)
        self.assertEqual(w.source_seq, 1)
        self.tick(8)
        self.assertFalse(w.active)
        self.assertEqual(w.misses, 6)

    def test_bad_data_cannot_refresh(self):
        w = self.tick(1, sample(1))
        for i, invalid in enumerate((
            sample(3), sample(3, t=10), sample(4, t=float("nan")), sample(5, center=[1, 2]),
            sample(6, normal=[0, 0, 0]), sample(7, normal=[0, np.inf, 0]), {}, sample(9, seq=3.5),
            sample(10, center=[np.nan, 0, 0]), sample(11, normal=["x", "y", "z"]),
        ), 2):
            self.tick(i, invalid)
            self.assertEqual(w.misses, i - 1)
            self.assertEqual(w.source_seq, 1)


if __name__ == "__main__":
    unittest.main()
