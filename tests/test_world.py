"""Geometry and visibility contracts. No graphics context or flight stack needed."""
import unittest

import numpy as np
from panda3d.core import GeomVertexReader, NodePath, Vec3

from sim3d.world import World, GROUND_Z


def vertices(path):
    data = path.node().getGeom(0).getVertexData()
    reader = GeomVertexReader(data, 'vertex')
    return np.array([tuple(reader.getData3f()) for _ in range(data.getNumRows())])


class WorldTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.render = NodePath('render')
        cls.center = (4., 9., 1.5)
        cls.normal = (-.6, -.8, 0.)
        cls.world = World(cls.render, cls.center, cls.normal, diameter=.11, decoy=(7., 1., 1.5))

    @classmethod
    def tearDownClass(cls):
        cls.render.removeNode()

    def test_bore_card_normal(self):
        ring = vertices(self.world.ring.find('**/printed fabric'))
        radius = np.linalg.norm(ring[:, [0, 2]], axis=1)
        self.assertAlmostEqual(radius.min(), .60, places=5)
        paper = vertices(self.world.paper)
        ink = paper[paper[:, 1] == 0]
        np.testing.assert_allclose(np.linalg.norm(ink, axis=1), .055, atol=1e-6)
        projected = self.world.paper.getQuat().xform(Vec3(0, -1, 0))
        np.testing.assert_allclose(tuple(projected), self.normal, atol=1e-6)

    def test_ground_clearance(self):
        self.assertLess(GROUND_Z, -.115)
        supports = self.world.ring.find('**/ring supports')
        self.assertAlmostEqual(vertices(supports)[:, 2].min()+self.center[2], GROUND_Z, places=5)

    def test_moving_paper_and_occlusion(self):
        self.world.set_gate_visible(False)
        self.world.set_target((4., 9.6, 1.6))
        self.assertTrue(self.world.ring.isHidden() and self.world.gate_shadow.isHidden())
        self.assertFalse(self.world.paper.isHidden() or self.world.decoy.isHidden())
        np.testing.assert_allclose(tuple(self.world.ring.getPos()), self.center)
        self.world.set_gate_visible(True)
        self.world.set_target(self.center, hidden=True)
        self.assertTrue(self.world.paper.isHidden())
        self.assertFalse(self.world.ring.isHidden() or self.world.gate_shadow.isHidden())
        self.world.set_target(self.center)


if __name__ == '__main__':
    unittest.main()
