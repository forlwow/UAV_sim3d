"""Submit and inspect isolated offline window experiments over the existing SSH alias."""

import argparse
import hashlib
import io
import json
import os
import re
import secrets
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from datetime import datetime
from pathlib import Path

from .worker import CASES, FINISHED, JOB

ROOT = Path(__file__).resolve().parents[2]
WORKER = Path(__file__).with_name("worker.py")
SIM_PATHS = (
    "deploy/window/recordings.py",
    "sim3d/__init__.py",
    "sim3d/window_loop",
    "sim3d/window_replay",
    "sim3d/assets.py",
    "sim3d/assets.json",
    "sim3d/curtain.json",
    "unity/Assets",
    "unity/linux",
    "unity-dxr/Assets/Editor/Curtain.cs",
)
VISION_PATHS = (
    "tools/window_seed",
    "vb09/__init__.py",
    "vb09/perception/__init__.py",
    "vb09/perception/window",
    "vb09/perception/ring/__init__.py",
    "vb09/perception/ring/frame.py",
)
EXTENSIONS = {".py", ".json", ".cpp", ".h", ".hpp", ".cs", ".hlsl", ".compute"}
PLUGIN = ("inspection.py", "quad_extract.py", "onnx_detect.py", "yolo26_dsE1280.pt", "VERSION.txt")


def default_vision():
    tree = Path.home() / ".codex/worktrees/window-localization/UAV_vision"
    return Path(os.environ.get("VISION_ROOT", tree if tree.is_dir() else ROOT.parent / "UAV_vision"))


def revision(root):
    return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()


def source_files(root, paths):
    raw = subprocess.check_output(["git", "ls-files", "-coz", "--exclude-standard", "--", *paths], cwd=root)
    for name in sorted(set(raw.decode().split("\0")) - {""}):
        p = root / name
        if p.suffix not in EXTENSIONS or not p.is_file() or any(x.startswith(".") for x in Path(name).parts):
            continue
        if "tests" in Path(name).parts or "__pycache__" in Path(name).parts:
            continue
        if p.resolve() != p:
            raise ValueError("linked source " + name)
        yield name, p


def pick_frame(path, cases):
    """The fetched directory and zero-based PNG name bind the four clicks to one exposure."""
    path = path.resolve(strict=True)
    if (len(cases) != 1 or path.parent.parts[-2:] != (cases[0], "left")
            or not re.fullmatch(r"\d{6}\.png", path.name)):
        raise ValueError("expected --cases CASE and fetched inputs/CASE/left/NNNNNN.png")
    points = json.loads(subprocess.check_output(
        [str(ROOT / ".venv/bin/python"), "-B", "-m", "deploy.window.pick", str(path)], cwd=ROOT
    ))
    if not points:
        raise ValueError("selection cancelled, no job submitted")
    return {cases[0]: dict(seq=int(path.stem) + 1, points=points)}


def package(args):
    stream = io.BytesIO()
    files = {}
    vision = args.vision.expanduser().resolve(strict=True)
    meta = {
        "kind": args.op,
        "cases": args.cases,
        "workers": args.workers,
        "limit": args.limit,
        "simple": getattr(args, "simple", False),
        "files": files,
        "vision_head": revision(vision),
        "sim_head": revision(ROOT),
        "worker_sha256": hashlib.sha256(WORKER.read_bytes()).hexdigest(),
    }
    if getattr(args, "pick", None):
        meta["selection"] = pick_frame(args.pick, args.cases)
    with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_DEFLATED) as archive:

        def add(name, path):
            data = path.read_bytes()
            if name == "sim/sim3d/window_loop/simple_clicks.json" and "selection" in meta:
                data = json.dumps(meta["selection"]).encode()
            if path.suffix != ".pt" and re.search(
                rb"-----BEGIN (?:OPENSSH |RSA |EC )?PRIVATE KEY-----|gh[pousr]_[A-Za-z0-9]{32,}", data
            ):
                raise ValueError("check potential credential in " + name)
            files[name] = hashlib.sha256(data).hexdigest()
            archive.writestr(name, data)

        for prefix, root, paths in (("sim/", ROOT, SIM_PATHS), ("vision/", vision, VISION_PATHS)):
            for name, path in source_files(root, paths):
                add(prefix + name, path)
        for name in (
            "vision/tools/window_seed/fpv.py",
            "vision/vb09/perception/window/mission.py",
            "sim/sim3d/window_loop/scene.py",
            "sim/sim3d/window_replay/runner.py",
        ):
            if name not in files:
                raise ValueError("missing source " + name)
        if args.plugin_dir:
            for name in PLUGIN:
                path = args.plugin_dir / name
                if name == "VERSION.txt" and not path.is_file():
                    continue
                add("plugin/" + name, path)
        archive.writestr("source.json", json.dumps(meta))
    return stream.getvalue(), meta


def ssh(host, op, name, *extra, data=None, output=subprocess.PIPE):
    src = WORKER.read_text()
    remote = "python3 -B -c " + shlex.quote("WORKER_SOURCE=" + repr(src) + "\nexec(WORKER_SOURCE)")
    remote += " " + shlex.join([op, name, *extra])
    cmd = [
        "ssh",
        "-T",
        "-o",
        "BatchMode=yes",
        "-o",
        "ClearAllForwardings=yes",
        "-o",
        "ConnectTimeout=15",
        "-o",
        "ServerAliveInterval=30",
        host,
        remote,
    ]
    result = subprocess.run(cmd, input=data or b"", stdout=output, check=True)
    if output == subprocess.PIPE:
        return json.loads(result.stdout)


def receive(stream, out, name):
    if out.exists() or out.is_symlink():
        raise FileExistsError(out)
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp, zipfile.ZipFile(stream) as z:
        folder = Path(tmp) / "result"
        for entry in z.infolist():
            if not re.fullmatch(
                r"(?:[A-Za-z0-9_-]+/)*[A-Za-z0-9._-]+\.(?:csv|json|jsonl|log|png)", entry.filename
            ):
                raise ValueError("invalid member " + entry.filename)
            path = folder / entry.filename
            path.parent.mkdir(parents=True, exist_ok=True)
            with z.open(entry) as src, path.open("xb") as dst:
                shutil.copyfileobj(src, dst)
        status = json.loads((folder / "status.json").read_text())
        if status["job"] != name or status["state"] not in FINISHED:
            raise ValueError("wrong result")
        folder.rename(out)
    return status


def fetch(args, name):
    out = (args.out or ROOT / "runs" / (name + ("-" + args.images if args.images else ""))).absolute()
    if out.exists() or out.is_symlink():
        raise FileExistsError(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryFile(dir=out.parent) as buf:
        ssh(args.host, "fetch", name, *([args.images, args.frames] if args.images else []), output=buf)
        buf.seek(0)
        status = receive(buf, out, name)
    return dict(status, out=str(out))


def arguments(argv=None):
    p = argparse.ArgumentParser(prog="./run remote", description=__doc__)
    commands = p.add_subparsers(dest="op", required=True)
    for action in ("replay", "closed-loop", "status", "fetch", "clean"):
        sub = commands.add_parser(action, allow_abbrev=False)
        sub.add_argument("--host", default="uav-dev")
        sub.add_argument("--dry-run", action="store_true", help="inspect request locally without SSH")
        if action in ("replay", "closed-loop"):
            sub.add_argument("--suite", choices=["window-nine"], default="window-nine")
            sub.add_argument("--vision", type=Path, default=default_vision())
            sub.add_argument(
                "--plugin-dir", type=Path, help="trusted plugin directory (default remote e51caf38)"
            )
            sub.add_argument("--cases", default="", help="comma-separated subset, e.g. J2,J4")
            sub.add_argument("--wait", action="store_true", help="wait and fetch summaries")
            sub.set_defaults(limit=650, workers=3)
            if action == "replay":
                sub.add_argument("--workers", type=int, choices=(1, 2, 3), default=3)
            else:
                sub.add_argument("--simple", action="store_true", help="four-click world-goal simulation")
                sub.add_argument("--pick", type=Path, help="click four corners on one fetched left PNG")
                sub.add_argument("--limit", type=int, default=650, help="short smoke only if below 650")
        else:
            sub.add_argument("job", nargs="?" if action == "status" else None, default="")
        if action in ("fetch", "replay", "closed-loop"):
            sub.add_argument("--out", type=Path)
            sub.set_defaults(images=None, frames="")
            if action == "fetch":
                sub.add_argument(
                    "--frames", default="", help="1-based subset, e.g. 1,25,30 (requires --images)"
                )
                sub.add_argument(
                    "--images", choices=sorted(CASES), help="include one closed-loop stereo sequence"
                )
        if action == "clean":
            sub.add_argument("--confirm", action="store_true", help="delete one completed job")
    a = p.parse_args(argv)
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", a.host):
        p.error("invalid host alias")
    if getattr(a, "job", "") and not JOB.fullmatch(a.job):
        p.error("invalid job ID")
    if hasattr(a, "cases"):
        a.cases = a.cases.split(",") if a.cases else []
        if not set(a.cases) <= CASES or len(set(a.cases)) != len(a.cases) or not 1 <= a.limit <= 650:
            p.error("invalid or duplicate cases, or invalid frame cap")
        if getattr(a, "pick", None) and (not a.simple or len(a.cases) != 1):
            p.error("--pick requires --simple and one case")
        if a.out and not a.wait:
            p.error("--out requires --wait")
    if getattr(a, "frames", ""):
        if not a.images or not re.fullmatch(r"[1-9]\d{0,2}(?:,[1-9]\d{0,2})*", a.frames):
            p.error("--frames needs --images CASE and one-based numbers")
        values = list(map(int, a.frames.split(",")))
        if max(values) > 650 or len(set(values)) != len(values):
            p.error("duplicate or out-of-range frame")
    if a.op == "clean" and not (a.confirm or a.dry_run):
        p.error("deletion requires --confirm")
    return a


def wait_for_job(args, name, result):
    # Never retry a submission. A transport error may follow a successful launch.
    failures = 0
    while result["state"] not in FINISHED:
        time.sleep(10)
        try:
            result = ssh(args.host, "status", name)
        except subprocess.CalledProcessError as error:
            if error.returncode != 255 or failures >= 3:
                raise
            failures += 1
            print(f"SSH unavailable, retrying status {failures}/3 for {name}", file=sys.stderr)
            continue
        failures = 0
        print(result["state"], result.get("tail", [])[-1:], file=sys.stderr, flush=True)
    return fetch(args, name)


def main(argv=None):
    args = arguments(argv)
    if args.op in ("replay", "closed-loop"):
        data, meta = package(args)
        if args.dry_run:
            return dict(host=args.host, vision=str(args.vision), bytes=len(data), **meta)
        if args.wait and args.out and (args.out.exists() or args.out.is_symlink()):
            raise FileExistsError(args.out)
        name = datetime.now().strftime("%Y%m%d-%H%M%S-") + args.op + "-" + secrets.token_hex(4)
        print("job", name, file=sys.stderr, flush=True)
        result = ssh(args.host, "submit", name, data=data)
        return wait_for_job(args, name, result) if args.wait else result
    if args.dry_run:
        return {"host": args.host, "op": args.op, "job": args.job}
    if args.op == "fetch":
        return fetch(args, args.job)
    return ssh(args.host, args.op, args.job)


if __name__ == "__main__":
    try:
        result = main()
        print(json.dumps(result, ensure_ascii=False, indent=2))
        if isinstance(result, dict) and "out" in result and result["state"] != "complete":
            sys.exit(1 if result["state"] == "rejected" else 2)
    except (OSError, ValueError, subprocess.CalledProcessError, zipfile.BadZipFile) as exc:
        print(
            "Window task failed: "
            + (
                f"command exited {exc.returncode}"
                if isinstance(exc, subprocess.CalledProcessError)
                else str(exc)
            ),
            file=sys.stderr,
        )
        sys.exit(2)
