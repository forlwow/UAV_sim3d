"""Executed by the SSH client on Ubuntu. stdout carries only the result ZIP."""
import fcntl
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile


def main():
    os.umask(0o077)
    base = Path.home() / "project"
    dev = base / "dev/UAV_sim3d"
    python = dev / ".venv/bin/python"
    if not python.is_file() or not (dev / "assets").is_dir():
        sys.exit("Missing ~/project/dev/UAV_sim3d Python environment or asset cache")
    pool = base / ".sim-deploy/render-jobs"
    pool.mkdir(parents=True, exist_ok=True)
    cache = pool / "build"
    cache.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=pool) as tmp:
        root = Path(tmp)
        with zipfile.ZipFile(io.BytesIO(sys.stdin.buffer.read())) as pack:
            manifest = json.loads(pack.read("source.json"))
            for name, digest in manifest["files"].items():
                path = root / name
                if not path.resolve().is_relative_to(root) or Path(name).is_absolute():
                    raise ValueError(name)
                data = pack.read(name)
                if hashlib.sha256(data).hexdigest() != digest:
                    raise ValueError(f"source mismatch {name}")
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
        (root / "assets").symlink_to(dev / "assets")
        (root / "runs").mkdir()
        (root / "runs/.linux-vulkan").symlink_to(cache)
        out = root / "output"
        with (pool / "gpu.lock").open("a") as lock:
            print("Waiting for the remote GPU", file=sys.stderr, flush=True)
            fcntl.flock(lock, fcntl.LOCK_EX)
            for cmd in (["unity/linux/run.py", "--out", out, *manifest["argv"]],
                        ["unity/linux/check.py", out]):
                subprocess.run([python, "-B", "-u", *cmd], cwd=root, stdin=subprocess.DEVNULL,
                               stdout=sys.stderr, check=True)
        with zipfile.ZipFile(sys.stdout.buffer, "w") as archive:
            for path in sorted(out.iterdir()):
                if path.is_file() and not path.is_symlink() and path.suffix in (".png", ".json"):
                    archive.write(path, path.name)


if __name__ == "__main__":
    main()
