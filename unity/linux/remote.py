"""Submit a source snapshot over SSH. No listening socket or port forwarding."""
from datetime import datetime
import hashlib
import io
import json
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import zipfile

from .options import arguments

ROOT = Path(__file__).resolve().parents[2]
WORKER = Path(__file__).with_name("remote_worker.py")
SOURCES = ("sim3d/__init__.py", "sim3d/assets.py", "sim3d/assets.json", "sim3d/curtain.json",
           "unity/Assets", "unity/linux", "unity-dxr/Assets/Editor/Curtain.cs")
EXTENSIONS = {".py", ".cs", ".cpp", ".h", ".hpp", ".hlsl", ".compute", ".json"}


def snapshot(root, argv):
    names = subprocess.check_output(
        ["git", "ls-files", "-co", "-z", "--exclude-standard", "--", *SOURCES], cwd=root)
    data = io.BytesIO()
    digests = {}
    with zipfile.ZipFile(data, "w", compression=zipfile.ZIP_DEFLATED) as pack:
        for name in sorted(set(names.decode().split("\0")) - {""}):
            path = root / name
            if path.suffix not in EXTENSIONS or not path.is_file():
                continue
            if path.is_symlink() or path.resolve() != path:
                raise ValueError(f"refusing linked source {name}")
            if any(part.startswith(".") for part in Path(name).parts):
                continue
            content = path.read_bytes()
            if re.search(rb"-----BEGIN (?:OPENSSH |RSA |EC )?PRIVATE KEY-----|gh[pousr]_[A-Za-z0-9]{32,}", content):
                raise ValueError(f"check potential credential in {name}")
            digests[name] = hashlib.sha256(content).hexdigest()
            pack.writestr(name, content)
        for name in ("unity/linux/run.py", "unity/Assets/Daylight.compute", "sim3d/assets.json"):
            if name not in digests:
                raise ValueError(f"missing render source {name}")
        manifest = dict(argv=argv, files=digests)
        pack.writestr("source.json", json.dumps(manifest, sort_keys=True))
    return data.getvalue(), manifest


def receive(stream, out, manifest):
    # Publish only a complete, CRC-checked result. Reject remote paths and links.
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp, zipfile.ZipFile(stream) as archive:
        stage = Path(tmp) / "result"
        stage.mkdir()
        for entry in archive.infolist():
            if not re.fullmatch(r"[A-Za-z0-9_-]+\.(?:png|json)", entry.filename):
                raise ValueError(f"unexpected result {entry.filename}")
            with archive.open(entry) as src, (stage / entry.filename).open("xb") as dst:
                shutil.copyfileobj(src, dst)
        report = json.loads((stage / "report.json").read_text())
        if not report["frames"] or not report["gpu"] or not (stage / "geometry.json").is_file():
            raise ValueError("empty result")
        for frame in report["frames"]:
            name = frame["file"]
            if (not re.fullmatch(r"[A-Za-z0-9_-]+\.png", name)
                    or not (stage / name).is_file() or not (stage / name).with_suffix(".json").is_file()):
                raise ValueError("missing or invalid frame")
        (stage / "source.json").write_text(json.dumps(manifest, indent=2))
        if out.exists() or out.is_symlink():
            raise FileExistsError(out)
        stage.rename(out)
    return report


def main():
    args = arguments(remote=True)
    argv = ["--scene", args.scene, "--glass", args.glass]
    for name in ("spin", "transmission"):
        if getattr(args, name) is not None:
            argv.extend(["--" + name, str(getattr(args, name))])
    argv.extend(args.jobs)
    out = (args.out or ROOT / "runs" / (datetime.now().strftime("%Y%m%d-%H%M%S-%f") + "-remote")).absolute()
    if out.exists() or out.is_symlink():
        raise FileExistsError(out)
    payload, manifest = snapshot(ROOT, argv)
    if args.dry_run:
        print(json.dumps(dict(host=args.host, out=str(out), **manifest), indent=2))
        return
    out.parent.mkdir(parents=True, exist_ok=True)
    print(f"{args.host} · {len(manifest['files'])} source files · {len(payload)} bytes", file=sys.stderr)
    command = ["ssh", "-T", "-o", "BatchMode=yes", "-o", "ClearAllForwardings=yes",
               "-o", "ConnectTimeout=15", "-o", "ServerAliveInterval=30", args.host,
               "python3 -c " + shlex.quote(WORKER.read_text())]
    with tempfile.TemporaryFile(dir=out.parent) as response:
        subprocess.run(command, input=payload, stdout=response, check=True)
        response.seek(0)
        report = receive(response, out, manifest)
    print(json.dumps(dict(out=str(out), gpu=report["gpu"], frames=[f["file"] for f in report["frames"]])))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.CalledProcessError, zipfile.BadZipFile) as error:
        sys.exit(f"Remote render failed ({error.returncode})" if isinstance(error, subprocess.CalledProcessError)
                 else f"Remote render failed: {error}")
