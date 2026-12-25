"""网页会话和上游离线位置环之间的适配器。只在 mission 子进程内加载桩。"""
import json
import logging
import math
import os
from queue import Empty
import random
import re
import time

import cv2
import numpy as np

from .terminal import Pilot, FlightOutput


DEFAULT = dict(x=0., y=0., yaw=0., tx=8., ty=0., tz=1.5, face=0., cm=20,
               delay=200, jitter=0, spike=0, spike_ms=800, view='chase')
LIMITS = dict(x=(-120, 120), y=(-120, 120), yaw=(-180, 180), tx=(-120, 120),
              ty=(-120, 120), tz=(.85, 12), face=(-180, 180), cm=(11, 20),
              delay=(0, 2000), jitter=(0, 1000), spike=(0, 100), spike_ms=(0, 3000))
VIEWS = ('chase', 'overhead', 'side', 'gate', 'field')


def settings(data):
    if not isinstance(data, dict) or set(data) != set(DEFAULT) or data['view'] not in VIEWS:
        raise ValueError('场景字段或机位不正确')
    for key, (lo, hi) in LIMITS.items():
        value = data[key]
        if type(value) not in (int, float) or not lo <= value <= hi:
            raise ValueError(f'{key} 需在 {lo} 至 {hi} 之间')
    return data.copy()


def normal(s):
    a = math.radians(s['face'])
    return np.array([-math.cos(a), -math.sin(a), 0.])


def command(key):
    if not isinstance(key, str) or not re.fullmatch(r'[wasdrfqe tjlmxgync0-9]|(y( [0-9]{1,6})?|n)\n|\n|\x7f', key):
        raise ValueError('仅支持仿真终端按键')
    return key


def atomic(path, content):
    tmp = path.with_name(path.name+'.part')
    tmp.write_bytes(content)
    tmp.replace(path)


class Interactive:
    """作为 run_sim 的离线场景与 gcs_gate 的内存输入，绝不打开实机端口。"""
    kind = 'reddot'
    n_recv = n_skip = 0

    def __init__(self, src, output):
        from vb09.common import wire
        from vb09.flight.height_config import HeightConfig
        self.wire = wire
        self.src, self.output = src, output
        plan = json.loads((output/'plan.json').read_text())
        self.s = s = settings(plan['scene'])
        self.profile = plan['profile']
        self.patrol = plan['patrol_live']
        self.height_active = HeightConfig.from_knobs(plan['knobs']).active
        self.geometry = plan['geometry']
        self.start, self.yaw = [s['x'], s['y'], 0.], s['yaw']
        self.normal = normal(s)
        src.CENTER = np.array([s['tx'], s['ty'], s['tz']], dtype=float)
        self.rng = random.Random(3)
        self.finished = False
        self.pilot = Pilot()
        self.terminal = FlightOutput()
        logger = logging.getLogger('rosout')
        logger.setLevel(logging.INFO)
        logger.addHandler(self.terminal)
        self.state, self.tel, self.fc = {}, {}, {}
        self.battery = None
        src.rospy.Subscriber('/mavros/battery', None, lambda m: setattr(self, 'battery', m.voltage))
        self.reader = os.open(output/'control', os.O_RDWR | os.O_NONBLOCK)
        self.buffer = b''
        src.rospy.Subscriber('/flight_ctrl/config', None,
                             lambda m: atomic(output/'config.json', m.data.encode()))

    def touches_paper(self, p, nose):
        if not -.15 < nose <= 0.:
            return False
        delta = p - self.src.CENTER
        return np.linalg.norm(delta - (delta @ self.normal)*self.normal) < .60

    def latency(self):
        s = self.s
        ms = max(0., s['delay'] + self.rng.uniform(-s['jitter'], s['jitter']))
        if self.rng.random()*100 < s['spike']:
            ms = max(ms, s['spike_ms'])
        return ms/1000.

    def operator(self, scene, data, veh):
        self.tel = data
        self.fc = dict(mode=veh.mode, armed=veh.armed, connected=True)
        try:
            self.buffer += os.read(self.reader, 8192)
        except BlockingIOError:
            pass
        seg = (data.get('gate') or {}).get('seg')
        keys = []
        while b'\n' in self.buffer:
            line, self.buffer = self.buffer.split(b'\n', 1)
            event = json.loads(line)
            if 'key' in event:
                if event.get('segment', seg) == seg:
                    keys.append(command(event['key']))
                else:
                    self.src.rospy.logwarn('阶段已切换，已忽略上一阶段的输入')
            elif not self.patrol and 'select' in event:
                from std_msgs.msg import String
                self.src.rospy._pub('/flight_ctrl/select', String(json.dumps(event['select'])))
        for key in self.pilot.dispatch(data.get('phase'), seg, keys, time.monotonic()):
            os.write(scene.tty, key.encode())
            scene.sent.append(key)
            print('终端', repr(key), flush=True)
        progress, events = self.terminal.snapshot()
        live = dict(progress=progress, events=events, key=self.pilot.last, reply=self.pilot.reply,
                    yaw=round(math.degrees(veh.yaw),1), tel=data, fc=self.fc, p=veh.p, v=veh.v, q=veh.quat(), state=self.state, battery=self.battery,
                    lag=round(scene.delays[-1], 1) if scene.delays else None, dropped=scene.dropped)
        atomic(self.output/'live.json', json.dumps(live, allow_nan=False).encode())

    def ground(self, scene):
        import gcs_gate
        self.scene = scene
        gcs_gate.main(offline=self)

    def get(self, timeout):
        while not self.src.rospy.is_shutdown():
            try:
                self.pending = self.scene.next_pair(timeout)
            except Empty:
                continue
            i, shot, ms, eyes = self.pending
            self.n_recv += 1
            self.n_skip = self.scene.dropped
            delays = self.scene.delays[-60:]
            lag = {}
            if delays:
                lag = dict(rtt_p50=float(np.median(delays)), rtt_p95=float(np.percentile(delays,95)),
                           rtt_ms=delays[-1], rtt_max=max(delays), rtt_n=len(delays))
            return dict(seq=i, t_cap=shot[-1], w=1920, h=540, eyes=eyes, sbs=True,
                        pose=dict(p=shot[1].tolist(), q=shot[2].tolist()), gate=self.state,
                        ph=json.dumps(self.tel), fc=self.fc, **lag)
        return None

    def result(self, msg):
        i, shot, ms, _ = self.pending
        if not msg['sim'] or msg['seq'] != i or msg['t_cap'] != shot[-1]:
            raise ValueError('离线 GCS 帧不匹配')
        if msg['rig'].get('size') != list(self.scene.rig.size):
            raise ValueError('双目分辨率不一致')
        bad = self.wire.peer_mismatch(msg['gate'], msg['rig'], self.src.DotConfig(), self.kind)
        if bad:
            raise ValueError('、'.join(bad))
        self.scene.arrivals.put((i, shot, msg['gate'], ms), timeout=1.)

    def preview(self, vis, meta, hud):
        from vb09.monitor.common import clean
        meta.update(sim=True, up_kb=None)
        for key, image in [('hud', cv2.resize(hud, (1280,720), interpolation=cv2.INTER_AREA)),
                           ('snapshot', vis)]:
            ok, buf = cv2.imencode('.jpg', image, [cv2.IMWRITE_JPEG_QUALITY, 80])
            if not ok:
                raise RuntimeError('GCS 画面编码失败')
            if key == 'snapshot':
                # 检测头和图像原子发布，避免网页点选取到另一帧的时间戳。
                atomic(self.output/'snapshot.bin', json.dumps(clean(meta), allow_nan=False).encode()+b'\n'+buf.tobytes())
            else:
                atomic(self.output/'hud.jpg', buf.tobytes())

    def finish(self, veh, rc, telem, config):
        self.finished = bool(telem and config and rc == 0 and not veh.armed and not veh.disarm_air)
        print('交互会话结束，正常落地', self.finished, '过纸记录', veh.cross, flush=True)
