"""Build a local replay. Only the recorded JPEGs remain external in offline mode."""
import argparse
import json
from pathlib import Path


def build(output, live=False):
    """Write index.html beside meta.json. Live mode reads frames over loopback HTTP."""
    output = Path(output)
    meta = json.loads((output / "meta.json").read_text(encoding="utf-8"))
    frames = []
    if not live:
        with (output / "frames.jsonl").open(encoding="utf-8") as source:
            frames = [json.loads(line) for line in source if line.strip()]
        if not frames:
            raise ValueError("没有可回放的图像帧")
        frames.sort(key=lambda frame: frame["t"])
    # Prevent logs or scenario names from closing the inert JSON script tag.
    data = json.dumps(dict(meta=meta, frames=frames, live=live), ensure_ascii=False,
                      allow_nan=False, separators=(",", ":")).replace("<", r"\u003c")
    template = Path(__file__).with_name("viewer.html").read_text(encoding="utf-8")
    dest = output / "index.html"
    dest.write_text(template.replace("<!--REPLAY_DATA-->", data), encoding="utf-8")
    return dest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="从本地任务记录生成离线回放")
    parser.add_argument("output", type=Path, help="含 meta.json 和 frames.jsonl 的任务目录")
    print(build(parser.parse_args().output))
