"""Camera/stream tests with no GPU, SSH, detection plugin or flight stack."""
import io
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

from unity.linux.dynamic import CAMERA, StereoRenderer, capture, catalog, request, vector


def v(x, y, z):
    return dict(x=x, y=y, z=z)


class DynamicStereo(unittest.TestCase):
    def setUp(self):
        # First J4 exposure from 20261229-window-e-hint, Direct3D12 DXR 4 spp.
        self.step = dict(index=99, target=58, d=8.004166374356116,
                         x=3.7474314358555443, y=.3623695254760803, yaw=-23.655492744172186,
                         pitch=-.24850292799901583, roll=-.8113229399229163, lighting="low_sun")
        self.panes = [{} for _ in range(198)]
        self.panes[48] = dict(center=v(-1.55, 8.55, 0))
        self.panes[58] = dict(center=v(6.5037498474, 8.480000496, -1.080000043),
                              normal=v(0, 0, -1), corners=[v(6.0835, 9.279, -1.08), v(6.924, 9.279, -1.08)])

    def test_dxr_exposure_and_stream_axes(self):
        pose = capture(self.step, self.panes, 4)
        expected = dict(left=[10.223319054, 8.842801094, -9.096373558],
                        right=[10.279044151, 8.841938972, -9.071959496],
                        forward=[-.4012326002, .0043371804, .9159659147],
                        up=[.0147100622, .9998903275, .0017090712])
        for name, ref in expected.items():
            np.testing.assert_allclose(vector(pose[name]), ref, rtol=0, atol=1e-6)
        a, b = [np.fromstring(request(pose, name).decode(), sep=" ") for name in ("left", "right")]
        np.testing.assert_array_equal(a[:4], [960, 540, 4, 1])
        np.testing.assert_array_equal(a[7:], b[7:])
        np.testing.assert_allclose(a[-3:], expected["up"], atol=1e-7)
        np.testing.assert_allclose(a[7:10], expected["forward"], atol=1e-7)
        np.testing.assert_allclose(b[4:7]-a[4:7], CAMERA["baseline"]*np.cross(a[-3:], a[7:10]))
        self.assertAlmostEqual(a[13]*960, CAMERA["fx"])

    def test_reject_invalid_scene_and_steps(self):
        panes = catalog({"panes": self.panes})["panes"]
        self.assertEqual([p["id"] for p in panes], list(range(198)))
        panes[48]["center"]["z"] = -.381
        with self.assertRaises(ValueError):
            catalog({"panes": panes})
        for fields in (dict(target=-1), dict(target=198), dict(roll=np.nan), dict(lighting="bad"),
                       dict(d=0), dict(stop=True), dict(pitch=360)):
            with self.assertRaises(ValueError):
                capture(dict(self.step, **fields), self.panes, 4)

    def test_requires_dry_run_and_preserves_archives(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                StereoRenderer(tmp)
            with self.assertRaises(ValueError):
                StereoRenderer(tmp, spp=0, dry_run=True)
            path = Path(tmp)/"poses.jsonl"
            path.write_text("sealed")
            with patch("subprocess.run") as run, self.assertRaises(FileExistsError):
                with StereoRenderer(tmp, dry_run=True):
                    self.fail()
            run.assert_not_called()
            self.assertEqual(path.read_text(), "sealed")

    def test_out_of_order_truncated_and_blank(self):
        pose = capture(self.step, self.panes, 4)
        r = StereoRenderer(".", dry_run=True)
        with self.assertRaises(ValueError):
            r.pair(self.step)
        for stream in (b"render 1 22\n", b"render 0 22\nshort"):
            r.proc = SimpleNamespace(stdin=io.BytesIO(), stdout=io.BytesIO(stream))
            with self.assertRaises(RuntimeError):
                r._eye(pose, "left", 0)
        stream = b"warmup 0 10\nrender 0 13\n"+bytes(960*540*3)
        r.proc = SimpleNamespace(stdin=io.BytesIO(), stdout=io.BytesIO(stream))
        with self.assertRaises(ValueError):
            r._eye(pose, "left", 0)


if __name__ == "__main__":
    unittest.main()
