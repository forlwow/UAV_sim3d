"""Offline window docking with the real inspection worker and Vulkan stereo renderer."""

import argparse
import os
import sys
import time
import traceback
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path

import cv2

from ..window_replay.runner import wait_for_retirement
from .runner import Rig, check, digest, encode, load, run_episode, warmup

CASES = load("cases.json")
WEIGHT = "4932db9fd034738888324fab0679a265d23a660b78f1df8afcc8f756e801429f"


@contextmanager
def session(worker):
    """The host retires its subprocess asynchronously. Finish before post-mission scoring."""
    try:
        with worker:
            yield worker
    finally:
        wait_for_retirement(worker)


def run(args):
    from tools.window_seed import fpv
    from tools.window_seed.fpv import InspectionWorker, WindowSettings, WindowTrial
    from vb09.perception.window import mission

    from unity.linux.dynamic import CAMERA, StereoRenderer

    selections = {}
    if args.simple:
        from .simple_trial import SimpleTrial
        from .simple_world import CENTER_WEIGHT, NORMAL_WEIGHT

        WindowTrial = SimpleTrial
        selections = load("simple_clicks.json")
    started = time.monotonic()
    cv2.setNumThreads(1)
    job = args.out.resolve()
    plugin = args.plugin.resolve(strict=True)
    weight = Path(os.environ.get("GLASS_WEIGHT", plugin.parent / "yolo26_dsE1280.pt")).resolve(strict=True)
    check(digest(weight) == WEIGHT, "wrong model")
    for key in list(os.environ):
        if key.startswith("GLASS_LSD_"):
            del os.environ[key]
    os.environ.update(
        GLASS_ENGINE="torch",
        GLASS_OVERLAP="1",
        GLASS_WEIGHT=str(weight),
        YOLO_AUTOINSTALL="false",
        YOLO_OFFLINE="true",
    )
    host = Path(fpv.__file__).resolve().parents[2]
    check(Path(mission.__file__).resolve().is_relative_to(host), "mixed vision hosts")
    files = {
        "inspection.py": plugin,
        "quad_extract.py": plugin.with_name("quad_extract.py"),
        "yolo26_dsE1280.pt": weight,
    }
    hashes = {name: digest(p) for name, p in files.items()}

    def host_snapshot():
        return {
            str(p.relative_to(host)): digest(p)
            for name in ("tools/window_seed", "vb09/perception/window")
            for p in sorted((host / name).rglob("*.py"))
        }

    profile = load("profile.json")
    # Only D5 starts at the lower bound of the visual handoff envelope.
    settings = {k: WindowSettings(**dict(profile, handoff_min_m=6.8 if k == "D5" else 7)) for k in args.cases}
    job.mkdir(exist_ok=False, parents=True)
    (job / "trial").mkdir()
    (job / "pred").mkdir()
    run_meta = dict(
        dry_run=True,
        cases=args.cases,
        plugin=hashes,
        host=host_snapshot(),
        config={k: asdict(v) for k, v in settings.items()},
        limit=args.limit,
        simple=args.simple,
    )
    if args.simple:
        run_meta["simple_control"] = dict(target_m=4.0, max_speed_mps=1.0, max_accel_mps2=0.8,
                                          missing_ticks=5, center_weight=CENTER_WEIGHT,
                                          normal_weight=NORMAL_WEIGHT, selection=selections)
    (job / "run.json").write_text(encode(run_meta))
    plan = {}
    with (
        StereoRenderer(job, spp=4, dry_run=True) as renderer,
        session(InspectionWorker(plugin, settings[args.cases[0]])) as worker,
    ):
        warmup(worker)
        rig = Rig(job, renderer, CAMERA)
        for key in args.cases:
            begin = time.monotonic()
            spec = run_episode(rig, key, CASES[key], worker, settings[key], WindowTrial, args.limit,
                               selection=selections[key] if args.simple else None)
            spec["wall_s"] = time.monotonic() - begin
            plan[key] = spec
            pending = job / "plan.json.tmp"
            pending.write_text(encode(plan))
            pending.replace(job / "plan.json")
            print("SEALED", key, spec["samples"], round(spec["wall_s"], 2), flush=True)
    check({name: digest(p) for name, p in files.items()} == hashes, "plugin or weights changed during run")
    check(run_meta["host"] == host_snapshot(), "host changed during run")
    from .score import score

    return score(job, time.monotonic() - started)


def main():
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument("--dry-run", action="store_true", required=True)
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--plugin", type=Path, required=True)
    cli.add_argument("--cases", default=",".join(CASES))
    cli.add_argument("--simple", action="store_true", help="replay the frozen left-view clicks")
    cli.add_argument("--limit", type=int, default=650)
    args = cli.parse_args()
    args.cases = args.cases.split(",")
    if not (
        set(args.cases) <= CASES.keys() and len(set(args.cases)) == len(args.cases) and 1 <= args.limit <= 650
    ):
        cli.error("Expected unique cases from " + ",".join(CASES) + " and 1–650 frames per case")
    try:
        return run(args)
    except Exception:
        traceback.print_exc()
        return 2


if __name__ == "__main__":
    sys.exit(main())
