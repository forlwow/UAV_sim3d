"""一份世界，两个校正后的机载视点，一个只供观察的外部视点。"""
import os
from pathlib import Path

import numpy as np


def setup_backend(backend):
    # WSLg 的窗口服务不可用时，Mesa 的无窗口 EGL 路径仍可用。
    os.environ.setdefault('EGL_PLATFORM', 'surfaceless')
    if backend == 'cpu':
        os.environ.update(GALLIUM_DRIVER='llvmpipe', LIBGL_ALWAYS_SOFTWARE='true')
    elif backend == 'd3d12' or (backend == 'auto' and Path('/dev/dxg').exists()):
        os.environ.setdefault('GALLIUM_DRIVER', 'd3d12')
        os.environ.setdefault('MESA_D3D12_DEFAULT_ADAPTER_NAME', 'NVIDIA')


class Renderer:
    def __init__(self, source, diameter=.20, backend='auto', world_factory=None):
        setup_backend(backend)
        from panda3d import core as p3
        p3.loadPrcFileData('', '''
load-display p3headlessgl
window-type offscreen
win-size 32 32
sync-video false
audio-library-name null
notify-level-device fatal
model-cache-dir
textures-power-2 none
framebuffer-srgb false
''')
        from direct.showbase.ShowBase import ShowBase
        self.p3 = p3
        self.base = base = ShowBase(windowType='offscreen')
        self.driver = base.win.gsg.driver_renderer
        self.root = base.render
        self.rig = rig = source.rig
        self.source = source
        self.eyes = []
        width, height = rig.size
        for index in range(2):
            lens = p3.PerspectiveLens()
            lens.setFilmSize(width, height)
            lens.setFocalLength(rig.f)
            # OpenCV 像素中心从 0 开始。Panda 的屏幕原点在画幅中心，y 向上。
            lens.setFilmOffset((width-1)*.5-rig.cx, rig.cy-(height-1)*.5)
            lens.setNearFar(.035, 300)
            self.eyes.append(self.buffer('eye'+str(index), rig.size, lens, 1))
        lens = p3.PerspectiveLens()
        lens.setAspectRatio(16/9)
        lens.setFov(65)
        lens.setNearFar(.06, 300)
        self.external = self.buffer('overview', (1280, 720), lens, 2)
        base.win.setActive(False)
        if world_factory is None:
            from .world import World
            world_factory = World
        self.world = world_factory(self.root, source.center, source.normal, diameter, source.decoy)
        self.world.vehicle.hide(p3.BitMask32.bit(1))
        self.root.setAntialias(p3.AntialiasAttrib.MMultisample)

    def buffer(self, name, size, lens, bit):
        p3 = self.p3
        fb = p3.FrameBufferProperties()
        fb.setRgbColor(True)
        fb.setRgbaBits(8, 8, 8, 8)
        fb.setDepthBits(24)
        fb.setMultisamples(4)
        tex = p3.Texture(name)
        buf = self.base.win.makeTextureBuffer(name, *size, tex, True, fb)
        if not buf:
            raise RuntimeError('无法创建离屏缓冲区 '+name)
        buf.setClearColor((.54, .78, .95, 1))
        cam = self.base.makeCamera(buf, lens=lens, scene=self.root, camName=name)
        cam.node().setCameraMask(p3.BitMask32.bit(bit))
        cam.reparentTo(self.root)
        return buf, tex, cam

    def read(self, output):
        _, tex, _ = output
        w, h = tex.getXSize(), tex.getYSize()
        # Panda3D 的默认原生格式为 BGR(A)，第一行从画幅下沿算起。
        arr = np.frombuffer(tex.getRamImage(), np.uint8).reshape(h, w, -1)
        import cv2
        return cv2.flip(cv2.cvtColor(arr, cv2.COLOR_BGRA2BGR) if arr.shape[2] == 4 else arr, 0)

    def place_eyes(self, pose):
        pose = np.asarray(pose)
        rotation = pose[:3, :3] @ self.rig.R1.T
        # Panda 相机本地坐标为右、前、上。Mat4 采用行向量。
        matrix = np.eye(4)
        matrix[:3, :3] = rotation[:, (0, 2, 1)].T
        matrix[2, :3] *= -1
        for i, (_, _, camera) in enumerate(self.eyes):
            matrix[3, :3] = pose[:3, 3] + rotation[:, 0] * (i*self.rig.B)
            camera.setMat(self.p3.Mat4(*matrix.ravel()))

    def outside(self, sample, view):
        cam = self.external[2]
        p = np.array(sample['p'])
        target = np.array(sample['target'])
        diff = target - p
        diff[2] = 0
        gap = np.linalg.norm(diff)
        forward = diff/max(gap, .001)
        side = np.array([forward[1], -forward[0], 0.])
        if view == 'field':
            pos = np.array([-6., -8., 4.6])
            focus = np.array([3., 5., .9])
        elif view == 'gate':
            pos = target + self.source.normal*2.6 + np.array([0., 0., .28])
            focus = target
        elif view == 'overhead':
            pos = target + np.array([0., -6., 15.])
            focus = (p+target)*.5
        elif view == 'side':
            pos = target + np.array([5., -4.5, 2.0])
            focus = target*.58 + p*.42
        else:
            # 机身左后上方观察；进入环前切到固定侧面，穿过时避免镜头翻转。
            if sample.get('seg') != 'preview' and np.dot(p-self.source.center, self.source.normal) < 1.85:
                pos = self.source.center + np.array([4., -4., 1.45])
                focus = .45*p + .55*self.source.center
            else:
                pos = p - 1.75*forward - .96*side + [0., 0., .65]
                focus = p + forward*min(gap*.50, 1.85)
                focus[2] = max(.20, p[2] + .35*(target[2]-p[2]) - .08)
        cam.setPos(*pos)
        cam.lookAt(*focus)

    def render(self, sample, overview=True, view='chase'):
        self.world.set_target(sample['target'], hidden=sample['hidden'])
        self.world.set_vehicle(sample['p'], sample['q'])
        self.place_eyes(sample['pose'])
        self.external[0].setActive(overview)
        if overview:
            self.outside(sample, view)
        self.base.graphicsEngine.renderFrame()
        return tuple(self.read(o) for o in self.eyes), self.read(self.external) if overview else None

    def close(self):
        self.base.destroy()
