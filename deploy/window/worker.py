"""Private SSH job service. Invoked by the client, no network listener."""

import fcntl
import hashlib
import io
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
import traceback
import zipfile
from contextlib import contextmanager
from pathlib import Path

WORKER_SOURCE = globals().get("WORKER_SOURCE", "")  # Supplied by the SSH bootstrap.
POOL = Path.home() / "project/.sim-deploy"
ROOT = POOL / "window"
JOBS = ROOT / "jobs"
PYTHON = ROOT / "venv/bin/python"
JOB = re.compile(r"\d{8}-\d{6}-(?:replay|closed-loop)-[0-9a-f]{8}")
FINISHED = ("complete", "rejected", "error", "interrupted")
BASELINE = {
    "inspection.py": "39161fbbcbe4ee4f444a137fbbe77be3b19865915f7c11a05fcb23e7969a0954",
    "quad_extract.py": "19cefdc77fe7c5ea1bd144a8a30871b9e455dcdcf4d5ed96af03ad9bf762fa0f",
    "onnx_detect.py": "30131c303f3e2565730402afa4847b097b0e56e5bace3b327729497dd48aa054",
    "yolo26_dsE1280.pt": "4932db9fd034738888324fab0679a265d23a660b78f1df8afcc8f756e801429f",
}
CASES = {"D5", "D7", "D8", "J1", "J2", "J3", "J4", "J5", "J6", "F9"}


def save(path, obj):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2))
    tmp.replace(path)


def read(path):
    return json.loads(path.read_bytes())


def job_path(name):
    if not JOB.fullmatch(name):
        raise ValueError("invalid job ID")
    job = JOBS / name
    if job.is_symlink():
        raise ValueError("linked job")
    return job


def alive(pid):
    if not pid:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def state(job):
    data = read(job / "status.json")
    if data["state"] not in FINISHED and not alive(data.get("pid")):
        if data.get("runner") and alive(-data["runner"]):
            data["state"] = "orphan-running"
        elif data.get("pid") or time.time() - data["created"] > 60:
            data["state"] = "interrupted"
    return data


@contextmanager
def gpu():
    path = POOL / "render-jobs/gpu.lock"
    path.parent.mkdir(exist_ok=True)
    with path.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield lock


def run_bounded(args, env, job, status, lock, timeout=7200):
    with subprocess.Popen(
        args, env=env, cwd=job / "sim", start_new_session=True, pass_fds=(lock.fileno(),)
    ) as runner:
        try:
            status["runner"] = runner.pid
            save(job / "status.json", status)
            return runner.wait(timeout)
        finally:
            # A failed interpreter or CUDA timeout must not leave plugin children running.
            if alive(-runner.pid):
                try:
                    os.killpg(runner.pid, signal.SIGTERM)
                    runner.wait(timeout=5)
                except (ProcessLookupError, subprocess.TimeoutExpired):
                    pass
                if alive(-runner.pid):
                    try:
                        os.killpg(runner.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass


def verify_recordings(out, cases, actual=None):
    expected = read(ROOT / "data/recordings.json")
    if actual is None:
        actual = read(out / "manifest.json")["cases"]
    if set(actual) != set(cases or CASES):
        raise ValueError("missing replay cases")
    for case, info in actual.items():
        for key in ("frames", "source_sha256", "image_digest"):
            if info[key] != expected[case][key]:
                raise ValueError(f"input mismatch: {case} {key}")


def unpack(job, data):
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        manifest = json.loads(z.read("source.json"))
        for rel, digest in manifest["files"].items():
            name = Path(rel)
            if name.is_absolute() or ".." in name.parts or name.parts[0] not in ("sim", "vision", "plugin"):
                raise ValueError("invalid archive path")
            content = z.read(rel)
            if hashlib.sha256(content).hexdigest() != digest:
                raise ValueError("bad hash " + rel)
            path = job / name
            path.parent.mkdir(exist_ok=True, parents=True)
            with path.open("xb") as f:
                f.write(content)
        return manifest


def submit(name):
    job = job_path(name)
    if not PYTHON.is_file():
        raise ValueError("missing window/venv")
    job.mkdir()
    try:
        manifest = unpack(job, sys.stdin.buffer.read())
        if manifest["kind"] not in ("replay", "closed-loop") or manifest["kind"] not in name:
            raise ValueError("invalid task")
        if not set(manifest["cases"]) <= CASES:
            raise ValueError("invalid cases")
        if hashlib.sha256(WORKER_SOURCE.encode()).hexdigest() != manifest["worker_sha256"]:
            raise ValueError("worker changed during snapshot")
        preinstalled = not (job / "plugin").exists()
        if preinstalled:
            shutil.copytree(ROOT / "plugins/e51caf38", job / "plugin")
        plugin = job / "plugin"
        manifest["plugin"] = {
            f.name: hashlib.sha256(f.read_bytes()).hexdigest() for f in plugin.iterdir() if f.is_file()
        }
        for required in ("inspection.py", "quad_extract.py", "yolo26_dsE1280.pt"):
            if required not in manifest["plugin"]:
                raise ValueError("missing " + required)
        if preinstalled:
            for key, digest in BASELINE.items():
                if manifest["plugin"].get(key) != digest:
                    raise ValueError("cached e51caf38 plugin changed: " + key)
        save(job / "source.json", manifest)
        (job / "sim/assets").symlink_to(Path.home() / "project/dev/UAV_sim3d/assets")
        (job / "sim/runs").mkdir()
        (POOL / "render-jobs/build").mkdir(exist_ok=True, parents=True)
        (job / "sim/runs/.linux-vulkan").symlink_to(POOL / "render-jobs/build")
        save(job / "status.json", {"job": name, "state": "submitted", "created": time.time()})
        (job / "worker.py").write_text(WORKER_SOURCE)
        with (job / "worker.log").open("xb") as log:
            subprocess.Popen(
                [str(PYTHON), "-B", "-u", "worker.py", "execute", name],
                cwd=job,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=log,
                start_new_session=True,
                close_fds=True,
            )
    except BaseException:
        shutil.rmtree(job)
        raise
    return state(job)


def execute(job):
    m = read(job / "source.json")
    status = state(job)
    status.update(state="queued", pid=os.getpid())
    save(job / "status.json", status)
    out = job / "output"
    plugin = job / "plugin"
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GLASS_", "ROS_", "PYTHON"))}
    env.update(
        OPENBLAS_NUM_THREADS="1",
        OMP_NUM_THREADS="1",
        MKL_NUM_THREADS="1",
        PYTHONDONTWRITEBYTECODE="1",
        PYTHONNOUSERSITE="1",
        PYTHONPATH=os.pathsep.join(str(job / d) for d in ("vision", "plugin", "sim")),
        GLASS_ENGINE="torch",
        GLASS_WEIGHT=str(plugin / "yolo26_dsE1280.pt"),
        GLASS_OVERLAP="1",
        YOLO_OFFLINE="true",
        YOLO_AUTOINSTALL="false",
        YOLO_CONFIG_DIR=str(job / "yolo"),
        MPLCONFIGDIR=str(job / "mpl"),
    )
    replay = m["kind"] == "replay"
    args = [
        str(PYTHON),
        "-B",
        "-u",
        "-m",
        "sim3d.window_replay" if replay else "sim3d.window_loop",
        "--dry-run",
        "--out",
        str(out),
    ]
    if replay:
        args += [
            "--host",
            str(job / "vision"),
            "--plugin-dir",
            str(plugin),
            "--recordings",
            str(ROOT / "data/closed"),
            "--workers",
            str(m["workers"]),
        ]
        if m["cases"]:
            args += ["--cases", *m["cases"]]
    else:
        args += ["--plugin", str(plugin / "inspection.py"), "--limit", str(m["limit"])]
        if m.get("simple"):
            args.append("--simple")
        if m["cases"]:
            args += ["--cases", ",".join(m["cases"])]
    try:
        with gpu() as lock:
            status.update(state="running", started=time.time())
            save(job / "status.json", status)
            print("running", args, flush=True)
            if replay:
                from sim.deploy.window.recordings import fingerprints

                actual = fingerprints(ROOT / "data/closed", m["cases"])
                verify_recordings(out, m["cases"], actual)
                status["inputs_prechecked"] = True
                save(job / "status.json", status)
            check = (
                "import torch,cv2,numpy,ultralytics,json; assert torch.cuda.is_available(); "
                "print(json.dumps(dict(gpu=torch.cuda.get_device_name(),torch=torch.__version__,"
                "cv2=cv2.__version__,numpy=numpy.__version__,ultralytics=ultralytics.__version__)))"
            )
            info = subprocess.check_output([str(PYTHON), "-B", "-c", check], env=env, text=True, timeout=90)
            save(job / "device.json", json.loads(info.strip().splitlines()[-1]))
            code = run_bounded(args, env, job, status, lock)
            if replay and (out / "manifest.json").exists():
                verify_recordings(out, m["cases"])
                status["inputs_verified"] = True
            report = out / ("scores/report.json" if replay else "acceptance.json")
            status["exit_code"] = code
            if code not in (0, 1) or not report.is_file() or not read(report):
                raise RuntimeError(f"run failed or incomplete, exit {code}")
            if replay and (not status.get("inputs_verified") or code):
                raise RuntimeError("replay failed or recorded input could not be verified")
            status["state"] = "complete" if code == 0 else "rejected"
    except (OSError, ValueError, KeyError, RuntimeError, subprocess.SubprocessError) as exc:
        traceback.print_exc()
        status.update(state="error", error=str(exc))
    status["finished"] = time.time()
    status["elapsed_s"] = round(status["finished"] - status.get("started", status["created"]), 2)
    save(job / "status.json", status)
    return status


def collect(job, case, frames="", stream=None):
    data = state(job)
    if data["state"] not in FINISHED:
        raise ValueError("job still active")
    if case and case not in CASES:
        raise ValueError("invalid case")
    out = job / "output"
    indices = [int(n) for n in frames.split(",")] if frames else []
    if indices and (not case or min(indices) < 1 or max(indices) > 650):
        raise ValueError("expected 1-based frame numbers")
    with zipfile.ZipFile(stream or sys.stdout.buffer, "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr("status.json", json.dumps(data))
        for filename in ("source.json", "device.json", "worker.log"):
            if (job / filename).is_file():
                z.write(job / filename, filename)
        for base in (out, out / "scores"):
            for p in sorted(base.glob("*")):
                if p.is_file() and not p.is_symlink() and p.suffix in (".json", ".csv", ".jsonl"):
                    z.write(p, str(p.relative_to(job)))
        for p in sorted(out.glob("env*/plugin.json")):
            z.write(p, str(p.relative_to(job)))
        if case:
            folder = out / "inputs" / case
            if not folder.is_dir():
                raise ValueError("no closed-loop images for " + case)
            images = (
                [folder / side / f"{i - 1:06d}.png" for side in ("left", "right") for i in indices]
                if indices
                else sorted(folder.glob("*/*.png"))
            )
            if not images or not all(p.is_file() and not p.is_symlink() for p in images):
                raise ValueError("no such stereo frame")
            for p in images:
                if p.is_file() and not p.is_symlink():
                    z.write(p, str(p.relative_to(job)), compress_type=zipfile.ZIP_STORED)


def main():
    os.umask(0o077)
    op, name, *extra = sys.argv[1:]
    JOBS.mkdir(exist_ok=True, parents=True)
    if op == "status" and not name:
        return [
            state(p)
            for p in sorted(JOBS.iterdir(), reverse=True)
            if JOB.fullmatch(p.name) and not p.is_symlink() and (p / "status.json").is_file()
        ][:30]
    job = job_path(name)
    if op == "submit":
        return submit(name)
    if op == "execute":
        return execute(job)
    if op == "fetch":
        collect(job, extra[0] if extra else None, extra[1] if len(extra) > 1 else "")
        return
    data = state(job)
    if op == "clean":
        if data["state"] not in FINISHED:
            raise ValueError("refusing active job")
        shutil.rmtree(job)
        return {"removed": name}
    if op != "status":
        raise ValueError("unknown operation")
    with (job / "worker.log").open("rb") as log:
        log.seek(max(0, os.fstat(log.fileno()).st_size - 4096))
        data["tail"] = log.read().decode(errors="replace").splitlines()[-6:]
    return data


if __name__ == "__main__":
    result = main()
    if result is not None:
        print(json.dumps(result, ensure_ascii=False))
