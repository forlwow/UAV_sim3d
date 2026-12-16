"""从实际左右目像素反算校验。需要可用的 EGL 渲染环境。"""
import os
from pathlib import Path
import unittest

import cv2
import numpy as np

from sim3d.renderer import Renderer
from sim3d.source import Source, DEFAULT_REPO


class StereoGeometryTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cv2.setNumThreads(1)
        cls.src = Source(Path(os.environ.get('UAV_VISION', DEFAULT_REPO)), 'patrol_dot20_dock')
        cls.renderer = Renderer(cls.src)

    @classmethod
    def tearDownClass(cls):
        cls.renderer.close()

    def test_calibrated_pair(self):
        src = self.src
        rig = src.rig
        for d in (2, 3, 5, 8, 10):
            with self.subTest(distance=d):
                # 完整机体外参和校正旋转，故每个 d 是机心到纸张的距离。
                frame = src.sample(src.center+src.normal*d, 25.)
                pose = np.array(frame['pose'])
                x, y, z = rig.R1 @ pose[:3,:3].T @ (src.center-pose[:3,3])
                expect = np.array([rig.f*x/z+rig.cx, rig.f*y/z+rig.cy])
                pair, _ = self.renderer.render(frame, False)
                for img in pair:
                    self.assertEqual(img.shape, (540,960,3))
                    self.assertEqual(img.dtype, np.uint8)
                hits = src.detector.process(*pair, 0.).cands
                c = min(hits, key=lambda c:np.linalg.norm([c.u,c.v]-expect))
                print(f'{d}m  中心 ({c.u:.2f}, {c.v:.2f})  视差 {c.disp:.3f}/{rig.f*rig.B/z:.3f} px')
                np.testing.assert_allclose([c.u,c.v], expect, atol=.45)
                self.assertAlmostEqual(c.disp, rig.f*rig.B/z, delta=.25)
                self.assertLess(abs(c.dy), .25)
                self.assertAlmostEqual(c.dmaj, .20*rig.f/z, delta=1.5)

    def test_oblique_and_hidden(self):
        sample = self.src.sample(self.src.p1,70)
        images, _ = self.renderer.render(sample,False)
        seen = self.src.detector.process(*images, 0.).cands
        self.assertTrue(any(abs(c.u-480)<10 and 4.7<c.disp<5.6 for c in seen))
        sample['hidden'] = True
        hidden, _ = self.renderer.render(sample,False)
        after = self.src.detector.process(*hidden, 1.).cands
        self.assertFalse(any(abs(c.u-480)<10 and abs(c.v-270)<12 for c in after))
        self.assertGreater(np.count_nonzero(hidden[0]!=images[0]), 100)

    def test_third_person_isolation(self):
        shot = self.src.sample(self.src.center+self.src.normal*3.,25.)
        a,_ = self.renderer.render(shot,True)
        # 固定双目位姿，单独把展示模型移到镜头前。机载画面不应出现它。
        shot['p'] = list(self.src.center+self.src.normal*1.5)
        b,_ = self.renderer.render(shot,True,'overhead')
        for left,right in zip(a,b):
            np.testing.assert_array_equal(left[90:350],right[90:350])


if __name__ == '__main__':
    unittest.main()
