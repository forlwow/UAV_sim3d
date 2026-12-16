"""同机私有 IPC。图像按请求返回，遥测走单独的非阻塞队列。"""
import os
import tempfile

import numpy as np
import zmq


def stage_at(data):
    phase = data.get('phase')
    gate = data.get('gate') or {}
    segment = (gate.get('seg') or phase) if phase == 'gate' else phase
    # 离开抵近/停靠后，遥测还保留上一个锁定结果，不能显示成仍在跟踪。
    step = (gate.get('track') or {}).get('step') if segment in ('align','hold','wait','commit') else ''
    return dict(seg=segment or 'init', step=step or '')


class Client:
    def __init__(self, output):
        directory = os.environ['SIM3D_IPC']
        self.ctx = zmq.Context()
        self.frames = self.ctx.socket(zmq.REQ)
        self.frames.setsockopt(zmq.RCVTIMEO, 8000)
        self.frames.setsockopt(zmq.SNDTIMEO, 3000)
        self.frames.connect('ipc://' + directory + '/camera')
        self.events = self.ctx.socket(zmq.PUSH)
        self.events.setsockopt(zmq.SNDHWM, 8)
        self.events.connect('ipc://' + directory + '/events')

    def capture(self, pose, position, quat_xyzw, target, hidden, stamp):
        self.frames.send_json(dict(pose=np.asarray(pose).tolist(), p=np.asarray(position).tolist(),
                                   q=np.asarray(quat_xyzw).tolist(), target=np.asarray(target).tolist(),
                                   hidden=bool(hidden), stamp=float(stamp)))
        images = self.frames.recv_multipart()
        if len(images) != 2:
            raise RuntimeError('渲染服务返回无效图像')
        return tuple(np.frombuffer(img, np.uint8).reshape(540, 960, 3) for img in images)

    def telemetry(self, data):
        event = stage_at(data)
        try:
            self.events.send_json(event, flags=zmq.NOBLOCK)
        except zmq.Again:
            pass

    def close(self):
        self.ctx.destroy(linger=0)


class Server:
    def __init__(self):
        self.temp = tempfile.TemporaryDirectory(prefix='uav3d-', dir='/tmp')
        self.directory = self.temp.name
        self.ctx = zmq.Context()
        self.frames = self.ctx.socket(zmq.REP)
        self.events = self.ctx.socket(zmq.PULL)
        self.frames.bind('ipc://' + self.directory + '/camera')
        self.events.bind('ipc://' + self.directory + '/events')
        self.status = dict(seg='', step='')

    def poll(self, timeout_ms=100):
        if self.frames.poll(timeout_ms):
            while self.events.poll(0):
                self.status = self.events.recv_json()
            return dict(**self.frames.recv_json(), **self.status)

    def respond(self, images):
        self.frames.send_multipart([memoryview(img) for img in images])

    def close(self):
        self.ctx.destroy(linger=0)
        self.temp.cleanup()
