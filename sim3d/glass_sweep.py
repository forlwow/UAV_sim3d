"""生成住宅日间对照组。每组都是独立双目帧，不拼作一条连续轨迹。"""
import argparse
import csv
import io
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from .facade import SUN
from .glass import DEFAULT, VIEWS, GlassLab, validate, write_pair, calibration
from .source import DEFAULT_REPO

SAMPLES = Path(__file__).resolve().parents[1]/'runs'/'glass-daylight.zip'


def sweep(lab, archive):
    frames, truth, metrics = [], [], []
    for view, camera in VIEWS.items():
        if view in ('office', 'block'):
            continue
        for sun in SUN:
            for transmit in (10, 50, 90):
                name = f'{view}/{sun}-{transmit}'
                params = validate(dict(DEFAULT, building='home', sun=sun, transmit=transmit, **camera))
                pair, _, pose = lab.capture(params, overview=False)
                result = lab.measure(params, *pair, pose)
                row = dict(name=name, T_WC=pose.tolist())
                write_pair(archive, row, name, pair)
                frames.append(row)
                truth.append(dict(name=name, **result))
                metrics.append(dict(view=view, sun=sun, transmit=transmit, candidates=len(result['items']),
                                    matched=result['matched'], complete=len(result['truth']),
                                    measured=sum(i['distance'] is not None for i in result['items'])))
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=list(metrics[0]))
    writer.writeheader()
    writer.writerows(metrics)
    archive.writestr('metrics.csv', buf.getvalue())
    archive.writestr('samples.json', json.dumps(dict(camera=calibration(lab.rig), samples=frames), allow_nan=False))
    archive.writestr('truth.json', json.dumps(truth, allow_nan=False))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repo', type=Path, default=os.environ.get("UAV_VISION",DEFAULT_REPO))
    parser.add_argument('--dry-run', action='store_true', required=True, help='只读模拟双目并写入本地样本包')
    args = parser.parse_args()
    SAMPLES.parent.mkdir(exist_ok=True)
    lab = GlassLab(args.repo)
    try:
        with TemporaryDirectory(dir=SAMPLES.parent) as folder:
            path = Path(folder)/SAMPLES.name
            with ZipFile(path, 'w') as archive:
                sweep(lab, archive)
            path.replace(SAMPLES)
            print(SAMPLES)
    finally:
        lab.renderer.close()


if __name__ == '__main__':
    main()
