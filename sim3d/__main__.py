"""本地室外双目模拟。默认只预览，任务一律使用离线 ROS 桩。"""
import argparse
from datetime import datetime
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time

import cv2
import numpy as np

from .renderer import Renderer
from .replay import build
from .session import Recorder, mission
from .source import Source, DEFAULT_REPO, SCENARIOS

ROOT = Path(__file__).resolve().parents[1]


def save(path, data):
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    temp.replace(path)


def git(repo, *parts):
    return subprocess.run(['git', '-C', str(repo), *parts], capture_output=True, text=True).stdout.strip()


def preview(renderer, recorder, view):
    """仅用于浏览场景，按预设机位拍摄，不能用作任务通过依据。"""
    source = renderer.source
    angle = np.degrees(np.arctan2(-source.normal[1], -source.normal[0]))
    for i, (pos, yaw, shot) in enumerate([
            (source.center + 3*source.normal, angle, view),
            (source.p1, 25., 'field'), (source.p1, 70., 'overhead'),
            (source.p1, 70., 'chase'), (source.center + 5*source.normal, angle, 'side'),
            (source.center + 3*source.normal, angle, 'gate')]):
        sample = source.sample(pos, yaw, 2.*i)
        start = time.perf_counter()
        pair, ext = renderer.render(sample, True, shot)
        ms = (time.perf_counter()-start)*1000
        cands = source.detector.process(*pair, sample['stamp']).cands
        recorder.save(sample, pair, ext, ms, [[c.u, c.v] for c in cands])
        print(f'{shot}  {ms:.1f} ms  左目候选 {len(cands)}')


class LocalHandler(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def end_headers(self):
        self.send_header('Cache-Control', 'no-store')
        super().end_headers()


def serve(output, port):
    handler = partial(LocalHandler, directory=str(output))
    httpd = ThreadingHTTPServer(('127.0.0.1', port), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    print(f'本地监看 http://127.0.0.1:{httpd.server_port}/', flush=True)
    return httpd


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('task', nargs='?', choices=['preview','inspect','replay','studio','dataset']+[s.removeprefix('patrol_dot20_') for s in SCENARIOS],
                        default='preview', help='replay 打开已有回放目录，preview 为预设机位，inspect 为键盘观察。其他选项运行真实任务和模拟终端')
    parser.add_argument('--repo', type=Path, default=Path(os.environ.get('UAV_VISION', DEFAULT_REPO)))
    parser.add_argument('--backend', choices=['auto','cpu','d3d12','system'], default='auto')
    parser.add_argument('--output', type=Path, help='新建运行目录，默认 runs/日期-任务')
    parser.add_argument('--fixed-ring', action='store_true', help='跟随压力测试，纸片在固定环后移动，可被环框遮挡')
    parser.add_argument('--view', choices=['chase','field','overhead','side','gate'], default='chase')
    parser.add_argument('--diameter', type=int, choices=range(11, 21), default=20, help='预览用红点直径，cm')
    parser.add_argument('--live', type=int, nargs='?', const=8765, metavar='PORT',
                        help='开启本机 HTTP 监看，任务结束后按 Ctrl+C 退出')
    parser.add_argument('--timeout', type=float, default=150., help='任务超时秒数')
    parser.add_argument('--lan', action='store_true', help='观察台或工作台向局域网和 100.64.0.0/10 开放')
    args = parser.parse_args()
    if args.lan and args.task not in ('inspect','studio'):
        parser.error('--lan 仅适用于 inspect 与 studio')
    host = '0.0.0.0' if args.lan else '127.0.0.1'
    if args.task == 'dataset':
        from .stereo_api import serve as serve_dataset
        return serve_dataset(args.live or 8771)
    if args.task == 'studio':
        from .studio import serve_studio
        return serve_studio(args.repo.resolve(strict=True), host, args.live or 8767, args.backend)
    if args.task == 'replay':
        from .catalog import ROOT as runs, build_catalog
        build_catalog()
        httpd = serve(runs, 8766 if args.live is None else args.live)
        print('仅查看已有录像，按 Ctrl+C 退出。', flush=True)
        try:
            while True:
                time.sleep(.5)
        except KeyboardInterrupt:
            httpd.shutdown()
            httpd.server_close()
        return 0
    follow = args.task in ('follow','follow_loss')
    if args.fixed_ring and not follow:
        parser.error('--fixed-ring 仅用于跟随场景')
    if args.task not in ('preview','inspect') and args.diameter != 20:
        parser.error('上游 dot20 任务断言固定 20 cm，其他尺寸请用 preview')
    scenario = 'patrol_dot20_' + ('dock' if args.task in ('preview','inspect') else args.task)
    repo = args.repo.resolve(strict=True)
    output = (args.output or ROOT/'runs'/(datetime.now().strftime('%Y%m%d-%H%M%S-%f')+'-'+args.task)).resolve()
    if repo == output or repo in output.parents:
        parser.error('请将录像和结果保存在 UAV_vision 目录之外')
    if output.exists():
        parser.error('此目录已存在，请换一个新的输出路径')
    cv2.setNumThreads(1)
    src = Source(repo, scenario)
    renderer = Renderer(src, args.diameter/100., args.backend)
    if args.task == 'inspect':
        from .inspect_scene import inspect
        try:
            inspect(renderer, 8765 if args.live is None else args.live, host)
        finally:
            renderer.close()
        return 0
    if follow and not args.fixed_ring:
        renderer.world.set_gate_visible(False)
    print('渲染设备', renderer.driver, '\n输出目录', output, flush=True)
    output.mkdir(parents=True)
    meta = dict(scenario=scenario if args.task != 'preview' else 'preview', result='running',
                revision=git(repo, 'rev-parse', '--short', 'HEAD'), changes=git(repo,'status','--porcelain'),
                sim_revision=git(ROOT,'rev-parse','--short','HEAD'), sim_changes=git(ROOT,'status','--porcelain'),
                renderer=renderer.driver, center=src.center.tolist(), normal=src.normal.tolist(),
                diameter=args.diameter/100., baseline=src.rig.B, focal=src.rig.f, size=src.rig.size,
                gate_visible=not follow or args.fixed_ring, fixed_ring_stress=args.fixed_ring,
                view=args.view, timestamp=datetime.now().isoformat(), seed=3)
    save(output/'meta.json', meta)
    recorder = Recorder(output)
    success = False
    httpd = None
    try:
        renderer.render(src.sample(src.p1, 70.))
        if args.live is not None:
            build(output, live=True)
            httpd = serve(output, args.live)
        if args.task == 'preview':
            preview(renderer, recorder, args.view)
            success = True
        else:
            success = mission(renderer, recorder, scenario, args.view, args.timeout)
    finally:
        recorder.finish()
        renderer.close()
        meta['result'] = ('preview' if args.task == 'preview' else 'pass') if success else 'fail'
        meta['saved_frames'] = len(recorder.records)
        if recorder.records:
            meta['duration_s'] = recorder.records[-1]['t']
            save(output/'meta.json', meta)
            print('离线回放', build(output), flush=True)
        else:
            save(output/'meta.json', meta)
        if not success:
            print('未通过，请查看', output/'mission.log', file=sys.stderr)
    if output.parent == ROOT/'runs' and recorder.records:
        from .catalog import build_catalog
        print('本地目录', build_catalog(), flush=True)
    if httpd:
        print('已结束，回放继续在本机提供。Ctrl+C 退出。', flush=True)
        try:
            while True:
                time.sleep(.5)
        except KeyboardInterrupt:
            httpd.shutdown()
            httpd.server_close()
    return 0 if success else 1


if __name__ == '__main__':
    sys.exit(main())
