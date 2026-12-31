"""Shared arguments for local and SSH execution of the Linux scene renderer."""
import argparse
from pathlib import Path
import re


def arguments(argv=None, *, remote=False):
    parser = argparse.ArgumentParser(
        prog="./run remote" if remote else None,
        description="Render Unity scene sources with Vulkan compute, without the Unity Editor.")
    parser.add_argument("--scene", choices=("residence", "curtain"), default="residence")
    parser.add_argument("--glass", choices=("optical", "legacy"), default="optical")
    parser.add_argument("--spin", type=float, help="environment rotation in turns (0..1)")
    parser.add_argument("--transmission", type=float, help="relative transmission (0..1)")
    parser.add_argument("--out", type=Path, help="new local output directory")
    if remote:
        parser.add_argument("--dry-run", action="store_true", help="inspect local snapshot without SSH")
        parser.add_argument("--host", default="uav-dev", help="SSH config alias for the render machine")
    parser.add_argument("jobs", nargs="*", metavar="SHOT:WIDTH:SPP:REPEATS")
    args = parser.parse_args(argv)
    if remote and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", args.host):
        parser.error("expected an SSH host alias")
    for value in (args.spin, args.transmission):
        if value is not None and not 0 <= value <= 1:
            parser.error("spin and transmission must be between 0 and 1")
    if not args.jobs:
        default = "facade" if args.scene == "residence" else "edge"
        args.jobs = [f"{default}:1920:64:{1 if remote else 3}"]
    for item in args.jobs:
        if not re.fullmatch(r"[A-Za-z0-9_-]+:[0-9]+:[0-9]+:[0-9]+", item):
            parser.error("expected SHOT:WIDTH:SPP:REPEATS")
        name, *values = item.split(":")
        width, samples, repeats = map(int, values)
        if width % 16 or not (16 <= width <= 3840 and 1 <= samples <= 1024 and 1 <= repeats <= 100):
            parser.error("width 16..3840 in multiples of 16, samples 1..1024, repeats 1..100")
        if name in ("left", "right") and width != 960:
            parser.error("calibrated stereo requires width 960")
    return args
