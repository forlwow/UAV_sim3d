"""构建本地回放。离线页自带半分辨率后备图，原图可读时使用原图。"""
import argparse
import base64
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path

import cv2


def thumbnail(directory, name):
    """只允许读取本场次 media 下的 JPEG，防止把其他文件打入离线页。"""
    path = directory / name
    if (Path(name).parent != Path('media') or path.suffix.lower() != '.jpg'
            or path.resolve().parent != directory.resolve()/'media'):
        raise ValueError(f'非法回放图片路径 {name}')
    image = cv2.imread(str(path), cv2.IMREAD_REDUCED_COLOR_2)
    if image is None:
        raise ValueError(f'回放原图缺失或损坏 {path}')
    ok, encoded = cv2.imencode('.jpg', image, [cv2.IMWRITE_JPEG_QUALITY, 75])
    if not ok:
        raise ValueError(f'无法生成回放缩略图 {path}')
    return base64.b64encode(encoded).decode('ascii')


def pack(output, frames):
    # 悬停和预检期间大量图像相同。以编码内容去重，记录只保存编号。
    unique = {}
    paths = (row[k] for row in frames for k in ('view', 'left', 'right'))
    with ThreadPoolExecutor(max_workers=4) as pool:
        images = pool.map(lambda name: thumbnail(output, name), paths)
        for row in frames:
            row['backup'] = {}
            for key in ('view', 'left', 'right'):
                data = next(images)
                row['backup'][key] = unique.setdefault(data, len(unique))
    return list(unique)


def build(output, live=False):
    """直播期间只读取本机文件流，结束时原子替换为可独立打开的回放。"""
    output = Path(output)
    meta = json.loads((output / "meta.json").read_text(encoding="utf-8"))
    frames, images = [], []
    if not live:
        with (output / "frames.jsonl").open(encoding="utf-8") as source:
            frames = [json.loads(line) for line in source if line.strip()]
        if not frames:
            raise ValueError("没有可回放的图像帧")
        frames.sort(key=lambda frame: frame["t"])
        images = pack(output, frames)
    data = json.dumps(dict(meta=meta, frames=frames, images=images, live=live), ensure_ascii=False,
                      allow_nan=False, separators=(",", ":")).replace("<", r"\u003c")
    template = Path(__file__).with_name("viewer.html").read_text(encoding="utf-8")
    dest = output / "index.html"
    temp = dest.with_suffix('.html.tmp')
    temp.write_text(template.replace("<!--REPLAY_DATA-->", data), encoding="utf-8")
    temp.replace(dest)
    return dest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="从本地任务记录生成离线回放")
    parser.add_argument("output", type=Path, help="含 meta.json 和 frames.jsonl 的任务目录")
    print(build(parser.parse_args().output))
