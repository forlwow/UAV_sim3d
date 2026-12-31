"""Replay the original stereo PNGs and operator inputs through the actual plugin."""

import hashlib
import json
import multiprocessing
import os
import sys
import time
from argparse import ArgumentParser
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from functools import partial
from pathlib import Path

# Reproduce the historical three-worker lane order and separate takeover test.
CASES = ["J2", "J3", "J4", "D5", "D7", "D8", "J1", "J5", "J6", "F9"]


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def dump(path, data):
    with path.open("x") as stream:
        json.dump(data, stream, ensure_ascii=False, allow_nan=False, indent=2, sort_keys=True)
        stream.write("\n")


def lines(path):
    return list(map(json.loads, path.read_bytes().splitlines()))


def check(cond, msg):
    if not cond:
        raise ValueError(msg)


def recordings(root, cases):
    found = {}
    for src in sorted(root.glob("lane?/run_*/pred/*.jsonl")):
        if src.stem in cases:
            check(src.stem not in found, "duplicate recording " + src.stem)
            found[src.stem] = src
    check(set(found) == set(cases), f"missing recordings: {sorted(set(cases) - set(found))}")
    return found


def sources(args):
    paths = [
        p
        for rel in ("tools/window_seed", "vb09/perception/window")
        for p in (args.host / rel).rglob("*.py")
    ]
    paths.extend(args.plugin_dir.glob("*.py"))
    paths.append(args.weight)
    return {str(p): sha(p) for p in sorted(paths)}


def checked_adapter(spec, *, adapter, path, weight, refit):
    # Runs in the real InspectionWorker child. Do not override any detection logic.
    obj = adapter(spec)
    module = obj.module
    q = Path(module.qx.__file__).resolve()
    p = Path(module.__file__).resolve()
    check(
        q == Path(spec).resolve().with_name("quad_extract.py") and p == Path(spec).resolve(),
        f"unexpected plugin paths: {p}, {q}",
    )
    check(module.ENGINE == "torch" and Path(module.WEIGHT).resolve() == weight, "wrong engine or weight")
    if refit != "plugin":
        check(os.environ.get("GLASS_LSD_REFIT") == "0", "global refit must be off")
    dump(
        path,
        {
            "plugin": str(p),
            "plugin_sha256": sha(p),
            "quad_extract": str(q),
            "quad_sha256": sha(q),
            "lsd_env": os.environ.get("GLASS_LSD_REFIT"),
            "engine": module.ENGINE,
            "weight": str(module.WEIGHT),
            "box_iou": module.BOX_IOU_MIN,
        },
    )
    return obj


def capture_inputs(row):
    """Allow only historical sensor samples, operator events and transport delay."""
    fields = ("seq", "index", "sensors", "keys", "sampled_delay_ms")
    click = row["click"]
    return dict(
        {key: row[key] for key in fields},
        click=None if not click else {k: click[k] for k in ("x", "y", "seq")},
    )


def run_case(fpv, trial_log, detector, settings, src, out):
    import cv2
    import numpy as np

    key, job = src.stem, src.parents[1]
    digest = sha(src)
    check(digest == src.with_suffix(".jsonl.sha256").read_text().split()[0], f"changed input: {src}")
    captures = [capture_inputs(row) for row in lines(src)]
    check(captures, "empty recording")
    cam = json.loads((job / "camera.json").read_bytes())
    intr = (*cam["size"], cam["fx"], cam["cx"], cam["cy"], cam["baseline"])
    print("start", key, len(captures), flush=True)
    start = time.perf_counter()
    image_hash = hashlib.sha256()
    with (
        fpv.WindowTrial(intr, detector, settings, out / "trial" / key, dry_run=True) as trial,
        (out / "pred" / (key + ".jsonl")).open("x") as pred,
    ):
        for seq, row in enumerate(captures, 1):
            check(row["seq"] == seq, f"bad source order: {key} #{seq}")
            images = []
            for eye in ("left", "right"):
                path = job / "inputs" / key / eye / f"{seq - 1:06d}.png"
                data = path.read_bytes()
                image_hash.update(hashlib.sha256(data).digest())
                im = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
                check(im is not None and im.shape[:2] == tuple(cam["size"][::-1]), f"bad image: {path}")
                images.append(im)
            t0 = time.perf_counter()
            rec = trial.step(
                *images, row["sensors"], seq, delay_s=row["sampled_delay_ms"] / 1000, keys=row["keys"]
            )
            elapsed_ms = 1000 * (time.perf_counter() - t0)
            c = row["click"]
            if c:
                c["accepted"] = bool(trial.click(c["x"], c["y"], c["seq"]))
            guide = trial.mission.control
            ctrl = getattr(guide, "control", None)
            rec.update(
                row,
                lock_snapshot=getattr(ctrl, "lock", None),
                rechecking=bool(getattr(guide, "rechecking", False)),
                center_cam=None,
                normal_cam=None,
                replay_step_ms=elapsed_ms,
            )
            obs = rec.get("obs") or {}
            if obs.get("center") is not None and obs.get("normal") is not None:
                s = row["sensors"]
                rec.update(
                    center_cam=(np.asarray(obs["center"]) - s["p"]) @ np.asarray(s["R"]),
                    normal_cam=np.asarray(obs["normal"]) @ np.asarray(s["R"]),
                )
            pred.write(trial_log.encode(rec) + "\n")
            if seq % 100 == 0 or row["keys"] or c:
                print("progress", key, seq, rec["stage"], rec["reason"], flush=True)
    errors = [ev for ev in lines(out / "trial" / key / "events.jsonl") if ev["event"] == "error"]
    info = {
        "source": str(src),
        "source_sha256": digest,
        "image_digest": image_hash.hexdigest(),
        "frames": len(captures),
        "errors": errors,
        "wall_s": round(time.perf_counter() - start, 3),
    }
    print("finished", key, info, flush=True)
    return info


def wait_for_retirement(worker, timeout=5.0):
    """Finish async plugin cleanup before ProcessPool tears down its children."""
    deadline = time.monotonic() + timeout
    for thread in tuple(worker._retiring):
        thread.join(max(0.0, deadline - time.monotonic()))
        check(not thread.is_alive(), "inspection retirement timed out")
    check(worker._proc is None and not multiprocessing.active_children(), "inspection process still active")


def run_lane(arg):
    args, lane, jobs = arg
    sys.path.insert(0, str(args.host))
    import cv2
    import numpy as np
    from tools.window_seed import fpv, inspection_worker, trial_log
    from vb09.perception.window import mission

    for mod in (fpv, inspection_worker, trial_log, mission):
        check(Path(mod.__file__).resolve().is_relative_to(args.host), f"mixed host: {mod.__file__}")
    cv2.setNumThreads(1)
    env = args.out / f"env{lane}"
    env.mkdir()
    os.environ.update(YOLO_CONFIG_DIR=str(env / "yolo"), MPLCONFIGDIR=str(env / "mpl"))
    dump(env / "versions.json", {"cv2": cv2.__version__, "numpy": np.__version__, "python": sys.version})

    def profile(src):
        return replace(fpv.WindowSettings.load(src.parents[1] / "browser.json"), weight=str(args.weight))

    def fingerprint(cfg):
        return cfg.weight, cfg.imgsz, cfg.conf, cfg.box_iou, cfg.corner_refit, cfg.min_box_px

    settings = profile(jobs[0])
    worker = inspection_worker.InspectionWorker(
        args.plugin_dir / "inspection.py", settings, timeout_s=10.0, startup_s=120.0
    )
    worker._adapter = partial(
        checked_adapter,
        adapter=worker._adapter,
        path=env / "plugin.json",
        weight=args.weight,
        refit=settings.corner_refit,
    )
    reports = {}
    try:
        with worker:
            for src in jobs:
                cfg = profile(src)
                check(fingerprint(cfg) == fingerprint(settings), "mixed model settings")
                reports[src.stem] = run_case(fpv, trial_log, worker, cfg, src, args.out)
    finally:
        wait_for_retirement(worker)
    return reports


def main():
    p = ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--dry-run", required=True, action="store_true")
    for name in ("recordings", "host", "plugin-dir", "out"):
        p.add_argument("--" + name, type=lambda s: Path(s).expanduser().resolve(), required=True)
    p.add_argument("--workers", type=int, default=1)
    p.add_argument("--cases", nargs="+", choices=CASES, default=CASES)
    args = p.parse_args()
    if not 1 <= args.workers <= len(CASES) or len(args.cases) != len(set(args.cases)):
        p.error("invalid parallelism or duplicate case")
    args.workers = min(args.workers, len(args.cases))
    args.weight = (args.plugin_dir / "yolo26_dsE1280.pt").resolve(strict=True)
    os.environ.update(
        PYTHONDONTWRITEBYTECODE="1",
        OMP_NUM_THREADS="1",
        OPENBLAS_NUM_THREADS="1",
        MKL_NUM_THREADS="1",
        GLASS_ENGINE="torch",
        GLASS_OVERLAP="1",
        YOLO_OFFLINE="true",
        YOLO_AUTOINSTALL="false",
    )
    for var in list(os.environ):
        if var.startswith("GLASS_LSD_"):
            del os.environ[var]
    inputs = recordings(args.recordings, args.cases)
    args.out.mkdir(parents=True, exist_ok=False)
    (args.out / "pred").mkdir()
    (args.out / "trial").mkdir()
    src = sources(args)
    config = {k: str(v) if isinstance(v, Path) else v for k, v in vars(args).items()}
    config.update(sources=src, script_sha256=sha(Path(__file__)))
    dump(args.out / "config.json", config)
    jobs = [inputs[key] for key in args.cases]
    start = time.perf_counter()
    with ProcessPoolExecutor(
        max_workers=args.workers, mp_context=multiprocessing.get_context("spawn")
    ) as pool:
        reports = list(
            pool.map(run_lane, [(args, i, jobs[i :: args.workers]) for i in range(args.workers)])
        )
    cases = {k: v for report in reports for k, v in report.items()}
    paths = [f for name in ("trial", "pred") for f in (args.out / name).rglob("*") if f.is_file()]
    paths += [args.out / "config.json"] + list(args.out.glob("env*/plugin.json"))
    files = {str(path.relative_to(args.out)): sha(path) for path in sorted(paths)}
    check(src == sources(args), "source changed during test")
    dump(
        args.out / "manifest.json", {"cases": cases, "files": files, "wall_s": time.perf_counter() - start}
    )
    check(not any(r["errors"] for r in cases.values()), "host logged errors, see manifest")
    # Only now, after all inference workers exited, permit access to simulation truth.
    from .score import score

    score(args.out)
