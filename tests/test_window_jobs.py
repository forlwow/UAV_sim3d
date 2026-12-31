"""No network or GPU. Exercise the SSH runner's file and lifecycle boundaries."""

import io
import json
import subprocess
import sys
import tempfile
import unittest
import zipfile
from contextlib import redirect_stderr
from pathlib import Path
from unittest.mock import patch

from deploy.window import client, recordings, worker


class WindowJobs(unittest.TestCase):
    name = "20261230-180000-replay-feca1234"

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name)
        self.job = self.base / self.name
        self.job.mkdir()
        (self.job / "sim").mkdir()

    def test_local_preview_and_rejections(self):
        with patch.object(client, "ssh", side_effect=AssertionError("SSH called")):
            with patch.object(client, "package", return_value=(b"data", {})):
                self.assertEqual(client.main(["replay", "--dry-run"])["bytes"], 4)
            for args in (
                ["clean", self.name],
                ["status", "../" + self.name],
                ["replay", "--cases", "J1,J1"],
                ["closed-loop", "--cases", "J7"],
                ["status", "--host", "-Ffile"],
                ["fetch", self.name, "--frames", "1"],
                ["fetch", self.name, "--images", "J4", "--frames", "0,1"],
            ):
                with self.subTest(args=args), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                    client.main(args)

    def test_wait_retries_queries_only_and_preflights_destination(self):
        with (
            patch.object(client, "package", return_value=(b"data", {})),
            patch.object(client.time, "sleep"),
            patch.object(client, "ssh") as call,
            patch.object(client, "fetch", return_value={"state": "complete"}) as fetch,
            redirect_stderr(io.StringIO()),
        ):
            with self.assertRaises(FileExistsError):
                client.main(["replay", "--wait", "--out", str(self.job)])
            call.assert_not_called()
            call.side_effect = [
                {"state": "submitted"},
                subprocess.CalledProcessError(255, "ssh"),
                {"state": "complete"},
            ]
            self.assertEqual(client.main(["replay", "--wait"])["state"], "complete")
            self.assertEqual([c.args[1] for c in call.call_args_list], ["submit", "status", "status"])
            self.assertEqual(len({c.args[2] for c in call.call_args_list}), 1)
            fetch.assert_called_once()

    def test_archive_rejects_traversal_and_wrong_hash(self):
        for name in ("sim/../../bad", "host/safe.py", "vision/normal.py", "/absolute"):
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w") as z:
                z.writestr("source.json", json.dumps({"files": {name: "bad digest"}}))
                z.writestr(name, b"x")
            with self.assertRaises(ValueError):
                worker.unpack(self.job, buf.getvalue())
            self.assertFalse((self.base / "bad").exists())

    def test_interrupt_recovery_and_selected_frames(self):
        worker.save(
            self.job / "status.json",
            {"job": self.name, "state": "running", "pid": 123, "runner": 456, "created": 0},
        )
        for side in ("left", "right"):
            path = self.job / "output/inputs/J2" / side
            path.mkdir(parents=True)
            for i in range(3):
                (path / f"{i:06d}.png").write_bytes(bytes([i]))
        with patch.object(worker, "alive", side_effect=lambda n: n == -456):
            self.assertEqual(worker.state(self.job)["state"], "orphan-running")
            with self.assertRaises(ValueError):
                worker.collect(self.job, "J2", stream=io.BytesIO())
        buf = io.BytesIO()
        with patch.object(worker, "alive", return_value=False):
            worker.collect(self.job, "J2", "1,3", stream=buf)
        out = self.base / "received"
        status = client.receive(buf, out, self.name)
        self.assertEqual(status["state"], "interrupted")
        self.assertEqual(sorted(p.read_bytes() for p in out.rglob("*.png")), [b"\0", b"\0", b"\2", b"\2"])
        with self.assertRaises(FileExistsError):
            client.receive(buf, out, self.name)

    def test_cleanup_protects_active_jobs(self):
        worker.save(self.job / "status.json", {"job": self.name, "state": "running", "pid": 1})
        with (
            patch.object(worker, "JOBS", self.base),
            patch.object(sys, "argv", ["worker", "clean", self.name]),
            patch.object(worker, "alive", return_value=True),
            patch.object(worker.os, "umask"),
        ):
            with self.assertRaises(ValueError):
                worker.main()
            self.assertTrue(self.job.exists())

    def test_no_partial_report(self):
        out = self.base / "received"
        for name in ("../evil.csv", "output/../../result.json", "output/run.sh", "output/valid.csv"):
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w") as z:
                z.writestr("status.json", json.dumps({"job": "wrong", "state": "complete"}))
                z.writestr(name, "x")
            with self.assertRaises(ValueError):
                client.receive(buf, out, self.name)
            self.assertFalse(out.exists())

    def test_bounded_process(self):
        status = {}
        with (self.base / "lock").open("a") as lock:
            with self.assertRaises(subprocess.TimeoutExpired):
                worker.run_bounded(
                    [sys.executable, "-c", "import time;time.sleep(20)"],
                    {},
                    self.job,
                    status,
                    lock,
                    timeout=0.1,
                )
            self.assertFalse(worker.alive(-status["runner"]))

    def test_input_identity(self):
        run = self.base / "data/closed/lane1/run_d5"
        (run / "pred").mkdir(parents=True)
        (run / "pred/D5.jsonl").write_text("{}\n")
        for side in ("left", "right"):
            folder = run / "inputs/D5" / side
            folder.mkdir(parents=True)
            (folder / "000000.png").write_bytes(side.encode())
        r = recordings.fingerprints(self.base / "data/closed")
        worker.save(self.base / "data/recordings.json", r)
        with patch.object(worker, "ROOT", self.base):
            worker.save(self.job / "manifest.json", {"cases": r})
            worker.verify_recordings(self.job, ["D5"])
            worker.verify_recordings(self.job, ["D5"], recordings.fingerprints(run.parents[1], ["D5"]))
            (run / "inputs/D5/left/000000.png").write_bytes(b"")
            with self.assertRaises(ValueError):
                worker.verify_recordings(self.job, ["D5"], recordings.fingerprints(run.parents[1], ["D5"]))
            r["D5"]["image_digest"] = "changed"
            worker.save(self.job / "manifest.json", {"cases": r})
            with self.assertRaises(ValueError):
                worker.verify_recordings(self.job, ["D5"])
