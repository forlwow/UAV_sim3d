"""离线任务运行器。渲染和飞行各在一个进程，录像只取渲染结果的副本。"""
import json
import os
from pathlib import Path
import subprocess
import sys
import time

import cv2

from .transport import Server, stage_at


class Recorder:
    def __init__(self, output):
        self.output = output
        (output / 'media').mkdir()
        self.records = []
        self.stream = (output / 'frames.jsonl').open('x', buffering=1)
        self.start = None
        self.last = -1.
        self.pending = {}
        self.reader = None

    def save(self, sample, eyes, external, ms, uv=None):
        if self.start is None:
            self.start = sample['stamp']
        info = {k: v for k, v in sample.items() if k != 'pose'}
        info.update(t=round(sample['stamp']-self.start, 4), ms=round(ms, 2))
        if uv is not None:
            info['uv'] = uv
        for key, image in zip(('view', 'left', 'right'), (external, *eyes)):
            info[key] = f'media/{len(self.records):05d}-{key}.jpg'
            if not cv2.imwrite(str(self.output/info[key]), image, [cv2.IMWRITE_JPEG_QUALITY, 93]):
                raise OSError('无法保存 '+info[key])
        self.records.append(info)
        # 直播按拍摄时间关联任务实际返回的候选，显示约落后两帧录像。
        if uv is not None:
            self.stream.write(json.dumps(info)+'\n')
        else:
            self.pending[info['stamp']] = info
            self.flush_detections()
        self.last = sample['stamp']

    def flush_detections(self):
        if self.reader is None:
            self.reader = (self.output/'detections.jsonl').open()
        while True:
            offset = self.reader.tell()
            line = self.reader.readline()
            if not line.endswith('\n'):
                self.reader.seek(offset)
                return
            frame = json.loads(line)
            stamp = frame['stamp']
            if stamp in self.pending:
                info = self.pending.pop(stamp)
                info['uv'] = [[c['u'], c['v']] for c in frame['pixels']]
                self.stream.write(json.dumps(info)+'\n')

    def finish(self):
        if self.reader is not None:
            self.flush_detections()
            self.reader.close()
        self.stream.close()
        detections = self.output/'detections.jsonl'
        if detections.is_file():
            telemetry = iter((self.output/'telemetry.jsonl').read_text().splitlines())
            events = (json.loads(line) for line in telemetry if line.strip())
            last, nxt = {'phase':'init'}, next(events, None)
            for row in self.records:
                while nxt and nxt['t'] <= row['stamp']:
                    last, nxt = nxt, next(events, None)
                row.update(stage_at(last))
                row.setdefault('uv', [])
            temp = self.output/'frames.tmp'
            temp.write_text(''.join(json.dumps(r)+'\n' for r in self.records))
            temp.replace(self.output/'frames.jsonl')


def mission(renderer, recorder, scenario, view, timeout):
    output = recorder.output
    server = Server()
    proc = None
    try:
        cmd = [sys.executable, '-B', '-u', '-m', 'sim3d.mission', '--scenario', scenario,
               '--repo', str(renderer.source.repo), '--output', str(output)]
        env = dict(os.environ, SIM3D_IPC=server.directory)
        env.pop('PYTHONPATH', None)
        with (output/'mission.log').open('x') as log:
            proc = subprocess.Popen(cmd, cwd=Path(__file__).resolve().parents[1], env=env,
                                    stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
        deadline = time.monotonic() + timeout
        previous = None
        stopping = False
        while proc.poll() is None:
            if scenario == 'interactive' and not stopping and (output/'stop.request').exists():
                stopping = True
                proc.terminate()
            if time.monotonic() > deadline:
                raise TimeoutError(f'超过 {timeout}s，终止离线子进程，日志见 {output}')
            sample = server.poll()
            if sample is None:
                continue
            stage = sample['seg'], sample['step'], sample['hidden']
            # 在穿环和制动阶段保留每一对图像，便于逐帧检查过环时刻。
            save = stage[0] in ('dash','brake') or sample['stamp']-recorder.last >= .17 or stage != previous
            before = time.perf_counter()
            eyes, outside = renderer.render(sample, save or scenario == 'interactive', view)
            ms = 1000*(time.perf_counter()-before)
            server.respond(eyes)
            if save:
                recorder.save(sample, eyes, outside, ms)
            if scenario == 'interactive':
                from .interactive import atomic
                ok, buf = cv2.imencode('.jpg', outside, [cv2.IMWRITE_JPEG_QUALITY, 73])
                if ok:
                    atomic(output/'outside.jpg', buf.tobytes())
            if stage != previous:
                print(f"{sample['stamp']-recorder.start:6.2f}s  {stage[0]} {stage[1]}",
                      '遮挡' if stage[2] else '', flush=True)
                previous = stage
        result = output/'mission.json'
        if proc.returncode != 0 or not result.exists():
            return False
        key = 'completed' if scenario == 'interactive' else 'passed'
        return bool(json.loads(result.read_text()).get(key))
    finally:
        if proc and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(3)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
        server.close()
