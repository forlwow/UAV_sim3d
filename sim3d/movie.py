"""按检测日志中的采集位姿重新渲染第三视角 MP4，全程不运行任务。"""
import argparse
import json
import os
from pathlib import Path
import subprocess

import cv2
import numpy as np

from .renderer import Renderer
from .source import DEFAULT_REPO, Source


def export(run, repo, backend):
    run = run.resolve()
    meta = json.loads((run/'meta.json').read_text())
    shots = [json.loads(line) for line in (run/'detections.jsonl').read_text().splitlines()]
    src = Source(repo, meta['scenario'])
    if not np.allclose(meta['center'],src.center) or not np.allclose(meta['normal'],src.normal):
        raise ValueError('当前版本的场景几何已变化，请切换至录像对应版本')
    movie = run/'flight.mp4'
    if movie.exists():
        raise FileExistsError(movie)
    renderer = Renderer(src, meta['diameter'], backend)
    r = renderer
    r.world.set_gate_visible(meta.get('gate_visible', True))
    for buf, _, _ in r.eyes:
        buf.setActive(False)
    fps = 30
    # 取离视频时间最近的一次真实采样。丢帧时保持邻近位姿，不外推控制结果。
    times = np.array([s['t'] for s in shots])
    indices = np.searchsorted(.5*(times[1:]+times[:-1]), np.arange(0.,times[-1],1/fps))
    tmp = run/'flight.partial.mp4'
    cmd = ['ffmpeg','-nostdin','-v','error','-y','-f','rawvideo','-pix_fmt','bgr24','-s','1280x720',
           '-r',str(fps),'-i','-','-an','-c:v','libx264','-threads','6','-preset','veryfast','-crf',
           '18','-pix_fmt','yuv420p','-movflags','+faststart',str(tmp)]
    previous = None
    try:
        with subprocess.Popen(cmd, stdin=subprocess.PIPE) as proc:
            for i in indices:
                if i != previous:
                    record = shots[i]
                    p, q = record['position'], record['quat_xyzw']
                    target = record['target']
                    r.world.set_target(target, record['hidden'])
                    r.world.set_vehicle(p,q)
                    view = 'field' if record['t'] < 8.2 else 'chase'
                    r.outside(dict(p=p, target=target), view)
                    r.base.graphicsEngine.renderFrame()
                    pixels = r.read(r.external).tobytes()
                    previous = i
                proc.stdin.write(pixels)
        if proc.returncode:
            raise RuntimeError(f'视频编码失败 {proc.returncode}')
        tmp.replace(movie)
    finally:
        r.close()
        tmp.unlink(missing_ok=True)
    return movie


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run',type=Path)
    parser.add_argument('--repo',type=Path,default=Path(os.environ.get('UAV_VISION',DEFAULT_REPO)))
    parser.add_argument('--backend',choices=['auto','cpu','d3d12','system'],default='auto')
    args = parser.parse_args()
    cv2.setNumThreads(1)
    print(export(args.run,args.repo,args.backend))
