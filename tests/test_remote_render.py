"""Local-only tests for the remote scene client. No GPU or SSH required."""
import contextlib
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from unity.linux import remote


def results(missing=False, unsafe=False):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("report.json", json.dumps({"gpu": "test", "frames": [{"file": "left.png"}]}))
        z.writestr("geometry.json", "{}")
        z.writestr("left.png", b"image")
        if not missing:
            z.writestr("left.json", "{}")
        if unsafe:
            z.writestr("../escape.json", "{}")
    return buf.getvalue()


class RemoteRender(unittest.TestCase):
    def test_snapshot_uses_working_tree(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            subprocess.run(["git", "init", "-q", tmp], check=True)
            for name in ["sim3d/assets.json", "unity/Assets/Daylight.compute", "unity/linux/run.py",
                         "runs/log.json", ".studio/site.json", "unity/linux/.private.json"]:
                p = root / name
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text("initial")
            subprocess.run(["git", "add", "unity/linux/run.py"], cwd=root, check=True)
            (root / "unity/linux/run.py").write_text("edited")
            payload, manifest = remote.snapshot(root, ["left:960:64:1"])
            self.assertEqual(len(manifest["files"]), 3)
            with zipfile.ZipFile(io.BytesIO(payload)) as z:
                self.assertEqual(z.read("unity/linux/run.py"), b"edited")
                self.assertIn("unity/Assets/Daylight.compute", z.namelist())

    def test_result_is_atomic(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "job"
            for data in (results(missing=True), results(unsafe=True), b"truncated"):
                with self.assertRaises((ValueError, zipfile.BadZipFile)):
                    remote.receive(io.BytesIO(data), out, {})
                self.assertFalse(out.exists())
            remote.receive(io.BytesIO(results()), out, {"scene": "curtain"})
            with self.assertRaises(FileExistsError):
                remote.receive(io.BytesIO(results()), out, {})
            self.assertEqual(json.loads((out / "source.json").read_text()), {"scene": "curtain"})

    def test_client_no_forwarding(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(remote, "snapshot", return_value=(b"job", {"files": {}})):
            out = Path(tmp) / "test run"
            with patch("sys.argv", ["remote", "--out", str(out), "left:960:4:1"]), \
                    patch.object(remote.subprocess, "run") as run, contextlib.redirect_stdout(io.StringIO()) as stdout:
                def submit(cmd, **kwargs):
                    self.assertIn("ClearAllForwardings=yes", cmd)
                    self.assertEqual(kwargs["input"], b"job")
                    kwargs["stdout"].write(results())
                run.side_effect = submit
                remote.main()
                self.assertEqual(json.loads(stdout.getvalue())["out"], str(out))
                run.assert_called_once()
            with patch("sys.argv", ["remote", "--dry-run"]), patch.object(remote.subprocess, "run") as run, \
                    contextlib.redirect_stdout(io.StringIO()):
                remote.main()
                run.assert_not_called()
