"""只导入本地视觉项目的标定、场景几何和 ROS 桩。"""
import sys
import math
from pathlib import Path

import numpy as np

DEFAULT_REPO = Path(__file__).resolve().parents[2] / 'UAV_vision'
SCENARIOS = ('patrol_dot20_dock', 'patrol_dot20_follow', 'patrol_dot20_dash',
             'patrol_dot20_side_dash', 'patrol_dot20_loss', 'patrol_dot20_follow_loss')


class Source:
    def __init__(self, repo, scenario):
        sys.dont_write_bytecode = True
        root = Path(repo).resolve(strict=True)
        self.repo = root
        sim = root / 'sim'
        for path in (sim / 'stubs/rospy.py', sim / 'dot20.py', root / 'stereo_calib.yaml'):
            if not path.is_file():
                raise FileNotFoundError(path)
        sys.path[:0] = [str(sim / 'stubs'), str(root), str(sim)]
        import rospy
        if Path(rospy.__file__).resolve() != sim / 'stubs/rospy.py':
            raise RuntimeError('离线项目只允许加载 sim/stubs/rospy.py')
        import dot20
        if Path(dot20.__file__).resolve() != sim / 'dot20.py':
            raise RuntimeError('意外的仿真源，请在独立进程内启动')
        self.rig = dot20.StereoRig.from_file(str(root / 'stereo_calib.yaml'), (1920, 1080), .5)
        self.center = dot20.CENTER.copy()
        self.decoy = dot20.DECOY.copy()
        self.p1 = dot20.P1.copy()
        # 与 run_sim.py 的场景摆放一致。真实任务看不到目标坐标。
        face = {'patrol_dot20_dash': 70, 'patrol_dot20_side_dash': 115}.get(scenario, 25)
        self.normal = -dot20.direction(face)
        cfg = dot20.CAM
        self.extrinsic = dot20.make_T_BC(cfg['cam_pitch_deg'], cfg['cam_roll_deg'], cfg['cam_yaw_deg'],
                                          [cfg['cam_x'], cfg['cam_y'], cfg['cam_z']])
        self.detector = dot20.DotDetectorCore(self.rig, dot20.DotConfig())

    def sample(self, p, yaw_deg, t=0.):
        yaw = math.radians(yaw_deg)
        q = [0., 0., math.sin(.5*yaw), math.cos(.5*yaw)]
        from vb09.common.geom import quat_to_R
        body = np.eye(4)
        body[:3, :3] = quat_to_R(*q)
        body[:3, 3] = p
        return dict(p=list(p), q=q, pose=(body @ self.extrinsic).tolist(), stamp=t,
                    target=self.center.tolist(), hidden=False, seg='preview', step='')
