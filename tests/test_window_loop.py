"""GPU-free checks of the portable docking benchmark and post-exposure audits."""

import csv
import tempfile
import unittest
from collections import Counter, defaultdict
from contextlib import redirect_stderr
from io import StringIO
from pathlib import Path
from unittest.mock import patch

import numpy as np

from sim3d.window_loop.__main__ import CASES, main
from sim3d.window_loop.audit import check_case, read_job
from sim3d.window_loop.compare import aggregate, batch_clock, dxr_eyes_ok, read_trace
from sim3d.window_loop.identity import audit_eyes
from sim3d.window_loop.runner import latencies, start
from sim3d.window_loop.scene import Scene
from sim3d.window_loop.score import reference_score, result
from sim3d.window_loop.truth import fail_axes, pane_basis
from unity.linux.dynamic import CAMERA, capture


def xyz(x, y, z):
    return {"x": x, "y": y, "z": z}


def pane(i, x=0.0):
    return {
        "id": i,
        "center": xyz(x, 0.0, 0.0),
        "normal": xyz(0.0, 0.0, -1.0),
        "corners": [xyz(x + i, j, 0.0) for i, j in ((-0.5, 0.6), (0.5, 0.6), (0.5, -0.6), (-0.5, -0.6))],
    }


class DockBench(unittest.TestCase):
    def test_historical_eye_comparison_preserves_failures(self):
        origin = {
            "via": "yolo",
            "left_polygon_iou": "0.88",
            "left_polygon_other_iou": "0",
            "right_polygon_iou": "",
            "right_polygon_other_iou": "",
        }
        self.assertTrue(dxr_eyes_ok(origin, "center_selected_window"))
        self.assertFalse(dxr_eyes_ok(origin, "coarse_anchor"))
        self.assertFalse(dxr_eyes_ok(dict(origin, via="stereo"), "current_fit"))
        self.assertFalse(dxr_eyes_ok(dict(origin, left_polygon_iou=""), "current_fit"))
        wrong = dict(origin, right_polygon_iou="0.2", right_polygon_other_iou="0.6")
        self.assertFalse(dxr_eyes_ok(wrong, "center_selected_window"))

    def test_cli_guard(self):
        base = ["sim3d.window_loop", "--plugin", "inspection.py", "--out", "out"]
        for args in [
            [],
            ["--dry-run", "--cases", "J2,J2"],
            ["--dry-run", "--cases", "J7"],
            ["--dry-run", "--limit", "0"],
        ]:
            with (
                self.subTest(args=args),
                patch("sys.argv", base + args),
                redirect_stderr(StringIO()),
                self.assertRaises(SystemExit) as e,
            ):
                main()
            self.assertEqual(e.exception.code, 2)

    def test_legacy_elapsed_and_passed_hold(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "J2-frames.csv"

            def trace(i):
                return {
                    "key": "J2",
                    "seq": i + 1,
                    "t": i / 5,
                    "pressed": "k" if i == 1 else "",
                    "stage": "DOCKED" if i >= 5 else "APPROACH",
                    "failures": "",
                    "yolo": True,
                    "plugin": True,
                    "quad": True,
                    "fit_ok": True,
                    "precise": False,
                    "normal_deg": 0.5,
                    "estimate_dd_cm": -7,
                    "dd_cm": -2,
                    "right_cm": 3,
                    "up_cm": -4,
                    "yaw_deg": -0.6,
                }

            with path.open("w", newline="") as f:
                writer = csv.DictWriter(f, fieldnames=trace(0))
                writer.writeheader()
                writer.writerows(trace(i) for i in range(306))
            result = {
                "exposures": 306,
                "approved": True,
                "docked_s": 1,
                "samples": 301,
                "in_bounds": 301,
                "accepted": True,
                "identity_ok": True,
            }
            data = read_trace(path, "J2", result)
            means = aggregate(["J2"], {"J2": data})
            self.assertEqual(means["k_dock_s_median"], 0.8)
            self.assertEqual(means["hold_abs_dd_cm_n"], 301)
            self.assertEqual(means["hold_abs_dd_cm_median"], 2)
            self.assertEqual(means["fit_abs_estimate_dd_cm_median"], 7)
            self.assertIsNone(aggregate([], {})["hold_abs_yaw_deg_median"])
            with self.assertRaisesRegex(ValueError, "K-to-dock mismatch"):
                read_trace(path, "J2", dict(result, k_dock_s=1.0))

    def test_batch_uses_wall_clock_not_lane_sum(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "closed").mkdir()
            (root / "closed/batch.log").write_text(
                "23:59:40 START a x\n23:59:50 START b y\n"
                "00:00:00 END b y 0 sealed True\n00:00:10 END a x 1 sealed True\n"
            )
            result = batch_clock(root / "verified", {})
            self.assertEqual((result["wall_s"], result["lanes"]), (30, 2))
            self.assertEqual(batch_clock(root, {"wall_s": 15.0})["lanes"], 1)

    def test_delay_model(self):
        self.assertEqual(set(CASES), {"D5", "D7", "D8", "J1", "J2", "J3", "J4", "J5", "J6", "F9"})
        for k, cfg in CASES.items():
            series = latencies(cfg, 80)
            self.assertEqual(series, latencies(cfg, 80))
            for i in range(0, 80, 20):
                self.assertEqual(
                    Counter(series[i : i + 20]),
                    {0.0: 20} if k == "F9" else {0.2: 12, 0.4: 7, 0.8: 1},
                )

    def test_seal_precedes_truth(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "pred").mkdir()
            (root / "pred/J1.jsonl").write_text("{}\n")
            (root / "pred/J1.jsonl.sha256").write_text("mismatch")
            with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
                read_job(root)

    def test_plant_independent_reintegration(self):
        spec = dict(CASES["J4"], hz=5, samples=115, offset=0)
        vehicle = start(spec, CAMERA)
        poses, rows = [], []
        panes = [pane(i) for i in range(198)]
        for i in range(spec["samples"]):
            cmd = {"v": [0.12, 0.13, 0.05] if i < 20 else [0.0, 0.0, 0.0], "yaw_rate": -0.27}
            pose = capture(vehicle.render(i), panes, 4)
            poses.append(pose)
            sensors = vehicle.sensors(i / 5)
            self.assertFalse({"target", "pane", "light", "center", "normal"}.intersection(sensors))
            rows.append(
                {
                    "index": i,
                    "seq": i + 1,
                    "t": i / 5,
                    "sensors": sensors,
                    "cmd": [*cmd["v"], cmd["yaw_rate"]],
                }
            )
            vehicle.advance(i / 5, cmd)
        check_case(spec, rows, poses, pane_basis(panes[58]))
        rows[7]["cmd"][1] = -0.5
        with self.assertRaises(ValueError):
            check_case(spec, rows, poses, pane_basis(panes[58]))

    def test_delayed_authority_scores_actual_eyes(self):
        scene = Scene([pane(0), pane(1, 1.25)], 0, CAMERA)
        poses = [
            {
                "index": i,
                "left": xyz(0, 0, -4),
                "right": xyz(CAMERA["baseline"], 0, -4),
                "up": xyz(0, 1, 0),
                "forward": xyz(0, 0, 1),
            }
            for i in range(2)
        ]
        l = scene.view([0.0, 0.0, -4.0], np.diag([1, -1, 1]))[0].tolist()
        r = scene.view([CAMERA["baseline"], 0.0, -4.0], np.diag([1, -1, 1]))[0].tolist()
        rows = [
            {
                "index": 0,
                "seq": 1,
                "source_seq": None,
                "raw_quad": l[0],
                "right_quad": r[1],
                "lock_valid": False,
            },
            {
                "index": 1,
                "seq": 2,
                "source_seq": 1,
                "raw_quad": l[0],
                "right_quad": r[0],
                "lock_valid": False,
            },
        ]
        ids = [
            {"active": False, "arrived": False},
            {"active": True, "arrived": False, "authorization_seq": 1},
        ]
        self.assertEqual(audit_eyes(scene, poses, rows, ids, [])["wrong_eye"], 1)
        rows[0]["right_quad"] = None
        self.assertEqual(audit_eyes(scene, poses, rows, ids, [])["missing_eye"], 1)
        rows[0]["right_quad"] = r[0]
        self.assertEqual(audit_eyes(scene, poses, rows, ids, [])["invalid_eye"], 0)

    def test_reference_limits_preserve_distance_duration_and_identity(self):
        row = dict(selected=True, identity_ok=True, wrong_old=0)
        edge = dict(stage="DOCKED", d_m=3.9, right_cm=-15., up_cm=15., yaw_deg=-2.5)
        samples = [edge] * 301
        self.assertTrue(reference_score(row, samples, 4.)["reference_accepted"])
        self.assertEqual(fail_axes(edge, 4.), "right|height|yaw")
        self.assertFalse(reference_score(row, samples[:-1], 4.)["reference_accepted"])
        for changed in (dict(selected=False), dict(identity_ok=False), dict(wrong_old=1)):
            self.assertFalse(reference_score(dict(row, **changed), samples, 4.)["reference_accepted"])
        for field, value, axis in (("d_m", 3.899, "distance"), ("d_m", 4.151, "distance"),
                                   ("right_cm", 15.01, "right"), ("up_cm", -15.01, "height"),
                                   ("yaw_deg", 2.501, "yaw")):
            first = dict(edge, **{field: value})
            score = reference_score(row, [first] + samples, 4.)
            self.assertFalse(score["reference_accepted"])
            self.assertEqual(score["reference_in_bounds"], 300)
            self.assertEqual(score["reference_failed_axes"], {axis: 1})
        gap = samples[:100] + [dict(stage="HOLD")] + samples
        self.assertEqual(reference_score(row, gap, 4.)["reference_in_bounds"], 100)

    def test_strict_from_first_dock(self):
        def simulate(seconds, excursion=False):
            frames = []
            for i in range(seconds * 5 + 1):
                rec = {
                    "d_m": 4.15,
                    "right_cm": 10.0,
                    "up_cm": 10.001 if excursion and i == 3 else 10.0,
                    "yaw_deg": 1.5,
                    "seq": i + 1,
                    "stage": "DOCKED",
                    "reason": "docked",
                    "lock_valid": True,
                    "fit_ok": False,
                    "precise": False,
                    "yolo": False,
                    "quad": False,
                    "plugin": False,
                    "process_ms": 0.0,
                    "infer_ms": None,
                    "pair_ms": None,
                }
                frames.append(dict(rec, failures=fail_axes(rec, 4.0)))
            rep = defaultdict(int, first_selected_ok=True, clicked=True)
            ident = defaultdict(int, clicks=[{"kind": "target", "iou": 1.0}])
            return result(
                "J1",
                "job",
                CASES["J1"],
                frames,
                frames,
                frames,
                ident,
                rep,
                defaultdict(int),
            )

        self.assertFalse(simulate(59)["accepted"])
        self.assertTrue(simulate(60)["accepted"])
        failed = simulate(61, True)
        self.assertFalse(failed["accepted"])
        self.assertEqual(failed["first_exceed_seq"], 4)
        self.assertEqual(failed["in_bounds"], 300)
