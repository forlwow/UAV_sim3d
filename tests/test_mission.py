"""本地快速回归，不启动飞控任务或渲染器。"""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from sim3d import mission


REPO = Path(os.getenv("UAV_VISION", Path(__file__).resolve().parents[2] / "UAV_vision")).resolve()


class MissionAdapterTest(unittest.TestCase):
    def test_output_guard(self):
        with self.assertRaises(ValueError):
            mission.run(REPO, REPO / "runs", "patrol_dot20_dock", None)

    def test_reject_foreign_ros(self):
        from types import SimpleNamespace
        with patch.dict(sys.modules, {"rospy": SimpleNamespace(__file__="/foreign/rospy.py")}), \
             patch.object(sys, "path", sys.path.copy()), patch.object(sys, "dont_write_bytecode", True):
            with self.assertRaisesRegex(RuntimeError, "rospy"):
                mission.load_fixture(REPO)

    def test_capture(self):
        # 原 Scene 会安装伪终端并注册 ROS 桩，在独立进程测试。
        with tempfile.TemporaryDirectory() as temp:
            subprocess.run([sys.executable, "-c", _CHECK, str(REPO)], check=True,
                           timeout=15, env=dict(os.environ, HOME=temp))


_CHECK = """
import io, json, sys, threading, time
from pathlib import Path
import numpy as np
from sim3d import mission

src = mission.load_fixture(Path(sys.argv[1]))
received = []

class Client:
    def capture(self, pose, xyz, q, target, hidden, stamp):
        received.append((pose, xyz, q, target, hidden, stamp))
        return src.render(scene.rig, pose, [] if hidden else scene.disks)

log = io.StringIO()
Scene = mission._scene_class(src, Client(), {}, io.StringIO(), log)
scene = Scene(-src.direction(25))
now = time.time()
p = [0., 0., 1.5]
q = (0., 0., 0., 1.)
scene.capture(now - .02, p, q)
scene.capture(now, p, q)
p[0] = 88.0
thread = threading.Thread(target=scene.process)
thread.start()
try:
    stop = time.monotonic() + 3.
    while not log.getvalue() and not scene.failure and time.monotonic() < stop:
        time.sleep(.01)
finally:
    src.rospy.signal_shutdown()
    thread.join(2)
assert not thread.is_alive() and not scene.failure, scene.failure
assert scene.dropped == 1 and len(received) == 1
pose, xyz, quat, target, hidden, stamp = received[0]
assert np.allclose(xyz, [0., 0., 1.5]) and np.allclose(quat, q)
assert np.allclose(target, src.CENTER) and not hidden and stamp == now
assert np.allclose(pose[:3, 3], xyz + scene.extrinsic[:3, 3])
data = json.loads(log.getvalue())
assert data["index"] == 2 and data["stamp"] == now and data["latency_ms"] >= 199
assert data["state"]["pose"] == "no_pose" and not data["state"].get("published")
assert scene.stats()["unfinished_at_shutdown"] == 0
"""


if __name__ == "__main__":
    unittest.main()
