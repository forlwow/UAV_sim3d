"""Download only the Poly Haven assets required by the selected renderer."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1] / "assets"
FILES = json.loads(Path(__file__).with_suffix(".json").read_text())
GROUPS = ("glass", "unity", "dxr", "optics", "all")


def valid(path, digest):
    if not path.is_file():
        return False
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest() == digest


def ensure(name, *, check=False, root=ROOT):
    entry = FILES[name]
    dest = root / name
    if valid(dest, entry["sha256"]):
        return dest
    if check:
        raise RuntimeError(f"素材缺失或校验失败: {name}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    print(f"下载 {name}", flush=True)
    # Concurrent renderer jobs may request the same HDRI. Publish only verified bytes.
    with tempfile.NamedTemporaryFile(dir=dest.parent, suffix=".part", delete=False) as f:
        tmp = Path(f.name)
    try:
        subprocess.run([
            "curl", "-fsSL", "--proto", "=https", "--connect-timeout", "20",
            "--max-time", "360", "--retry", "3", "-A", "UAV_sim3d asset preparation",
            "-o", str(tmp), entry["url"],
        ], check=True)
        if not valid(tmp, entry["sha256"]):
            raise RuntimeError(f"SHA-256 校验失败: {name}")
        tmp.replace(dest)
    finally:
        tmp.unlink(missing_ok=True)
    return dest


def prepare(group, check=False):
    if group not in GROUPS:
        raise ValueError(group)
    names = [name for name, spec in FILES.items() if group == "all" or group in spec["groups"]]
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda name: ensure(name, check=check), names))
    print(f"{group} 已校验 {len(names)} 个素材")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("group", choices=GROUPS)
    parser.add_argument("--check", action="store_true", help="仅检查本地文件，不下载")
    args = parser.parse_args()
    prepare(args.group, args.check)
