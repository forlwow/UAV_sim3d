"""Single-frame click selection must run without the vision host or a desktop."""

from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

import cv2
import numpy as np

from sim3d.window_loop.manual import _side_disparity, collect_clicks, measure_clicks


class ManualSelection(unittest.TestCase):
    def setUp(self):
        self.camera = (320, 240, 500., 159., 119., .08)
        self.cfg = SimpleNamespace(min_edge_px=12, position_min_m=2., max_fb_px=1.5, max_y_px=1.5, min_disp_px=1.)
        self.left = np.full((240, 320, 3), 190, np.uint8)
        for x in (8, 110, 212):
            cv2.rectangle(self.left, (x, 50), (x+90, 180), (50, 75, 45), -1)
        self.points = np.array([[110, 50], [200, 50], [200, 180], [110, 180]])
        self.right = np.roll(self.left, -5, axis=1)

    def measure(self, q, right=None):
        return measure_clicks(self.left, self.right if right is None else right, q, self.camera, self.cfg)

    def test_offset_clicks_snap_to_selected_pane(self):
        inp = self.points + [[2, -2], [1, 3], [2, -1], [-3, 2]]
        original = self.left.copy()
        m = self.measure(inp)
        # A raster step lies halfway between the two differently colored samples.
        edges = self.points + [[-.5, -.5], [.5, -.5], [.5, .5], [-.5, .5]]
        np.testing.assert_allclose(m["raw_quad"], edges, atol=.5)
        np.testing.assert_allclose(m["right_quad"], edges - [5, 0], atol=.5)
        np.testing.assert_allclose(m["disp"], 5., atol=.05)
        np.testing.assert_allclose(m["box"], [109.5, 49.5, 200.5, 180.5], atol=.5)
        np.testing.assert_array_equal(self.left, original)
        self.assertAlmostEqual(m["stereo_depth_m"], 8., delta=.04)

    def test_peer_measurement_is_not_a_copy(self):
        m = self.measure(self.points, np.roll(self.right, 1, axis=0))
        np.testing.assert_allclose(np.subtract(m["right_quad"], m["raw_quad"])[:, 1], 1., atol=.05)
        for invalid in (np.zeros_like(self.right), self.left, np.roll(self.right, 6, axis=0)):
            with self.subTest(variance=invalid.var()):
                self.assertIsNone(self.measure(self.points, invalid))

    def test_recovers_dark_vertical_seals_from_a_shifted_prediction(self):
        left = np.full_like(self.left, 165)
        cv2.rectangle(left, (110, 50), (200, 180), (125, 125, 125), -1)
        for x in (110, 200):
            cv2.line(left, (x, 50), (x, 180), (30, 30, 30), 2)
        guess = self.points - [9, 0]
        result = measure_clicks(left, np.roll(left, -5, axis=1), guess, self.camera, self.cfg)
        self.assertIsNotNone(result)
        np.testing.assert_allclose(np.array(result["raw_quad"])[:, 0], self.points[:, 0], atol=1.)
        np.testing.assert_allclose(result["disp"], 5., atol=.1)

    def test_jamb_matches_need_support_and_agreement_with_the_corner_seed(self):
        a, b = [cv2.cvtColor(im, cv2.COLOR_BGR2GRAY) for im in (self.left, self.right)]
        top, bottom = self.points[[0, 3]]
        # The bottom of the edge is hidden, leaving enough consistent scanlines.
        b[136:] = 190
        self.assertAlmostEqual(_side_disparity(a, b, top, bottom, 22, 5), 5., delta=.1)
        self.assertIsNone(_side_disparity(a, b, top, bottom, 22, 9))
        b[100:] = 190
        self.assertIsNone(_side_disparity(a, b, top, bottom, 22, 5))

    def test_corner_error_is_corrected_before_reverse_tracking(self):
        lk = cv2.calcOpticalFlowPyrLK
        calls = []

        def drift(a, b, points, initial, **kwargs):
            calls.append(points.copy())
            matched, valid, err = lk(a, b, points, initial, **kwargs)
            if len(calls) == 1:
                matched[0, 0] += 2.
            return matched, valid, err

        with patch.object(cv2, "calcOpticalFlowPyrLK", side_effect=drift):
            measured = self.measure(self.points)
        np.testing.assert_allclose(measured["disp"], 5., atol=.1)
        np.testing.assert_allclose(calls[1], measured["right_quad"])

    def test_invalid_input(self):
        q = self.points
        for invalid in (None, q[:3], q[::-1], q[[1, 2, 3, 0]], q[[0, 2, 1, 3]], q*0, q+300, q*np.nan):
            with self.subTest(points=invalid):
                self.assertIsNone(self.measure(invalid))
        self.assertIsNone(self.measure(q, self.right[:, :160]))
        self.left.fill(0)
        self.assertIsNone(self.measure(q))

    def test_click_order_undo_cancel_and_frozen_frame(self):
        tk = MagicMock()

        def enter():
            bindings = {args[0]: args[1] for args, _ in canvas.bind.call_args_list}
            click = bindings["<Button-1>"]
            click(SimpleNamespace(num=1, x=1, y=1))
            bindings["<Button-3>"](SimpleNamespace(num=3))
            for x, y in self.points:
                click(SimpleNamespace(num=1, x=x, y=y))

        with patch.dict("sys.modules", {"tkinter": tk}):
            root = tk.Tk.return_value
            canvas = tk.Canvas.return_value
            root.mainloop.side_effect = enter
            np.testing.assert_array_equal(collect_clicks(self.left), self.points)
            decoded = np.frombuffer(tk.PhotoImage.call_args.kwargs["data"], np.uint8)
            np.testing.assert_array_equal(cv2.imdecode(decoded, cv2.IMREAD_COLOR), self.left)
            root.mainloop.side_effect = lambda: root.protocol.call_args.args[1]()
            self.assertIsNone(collect_clicks(self.left))
            self.assertEqual(root.destroy.call_count, 2)
