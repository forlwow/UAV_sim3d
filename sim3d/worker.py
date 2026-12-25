"""每次交互仿真独立创建渲染上下文，复用任务子进程和录像器。"""
import json
from pathlib import Path
import sys
import numpy as np
import cv2

from .__main__ import git, save, ROOT
from .interactive import settings, normal
from .renderer import Renderer
from .replay import build
from .session import mission, Recorder
from .source import Source


def run(repo, output, backend):
    if repo == output or repo in output.parents:
        raise ValueError('录像目录不能位于飞机项目内')
    cv2.setNumThreads(1)
    plan = json.loads((output/'plan.json').read_text())
    s = settings(plan['scene'])
    src = Source(repo, 'interactive')
    src.center = np.array([s['tx'], s['ty'], s['tz']], dtype=float)
    src.normal, src.decoy = normal(s), None
    renderer = Renderer(src, s['cm']/100., backend)
    meta = dict(scenario='interactive', result='running', center=src.center.tolist(),
                normal=src.normal.tolist(), diameter=s['cm']/100., renderer=renderer.driver,
                view=s['view'], size=src.rig.size, baseline=src.rig.B, focal=src.rig.f,
                revision=git(repo,'rev-parse','--short','HEAD'), changes=git(repo,'status','--porcelain'),
                sim_revision=git(ROOT,'rev-parse','--short','HEAD'), sim_changes=git(ROOT,'status','--porcelain'),
                scene=s, config_digest=plan['config_digest'], seed=3, gate_visible=True)
    save(output/'meta.json', meta)
    recorder = Recorder(output)
    ok = False
    try:
        renderer.render(src.sample([s['x'], s['y'], 0.], s['yaw']))
        ok = mission(renderer, recorder, 'interactive', s['view'], 1200)
    finally:
        renderer.close()
        recorder.finish()
        meta.update(result='已结束' if ok else 'fail', saved_frames=len(recorder.records))
        save(output/'meta.json', meta)
        if recorder.records:
            build(output)
            from .catalog import build_catalog
            build_catalog()
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(run(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve(), sys.argv[3]))
