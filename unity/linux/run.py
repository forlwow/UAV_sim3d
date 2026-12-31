"""Offline Ubuntu renderer for Daylight.compute. See README.md for job format."""
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import shutil
import statistics
import subprocess
import sys
import tempfile
import time

import cv2
import numpy as np

from options import arguments
from prepare import HERE, ROOT, compile_scene, compile_shader, textures, xyz


def build():
    source = HERE / "render.cpp"
    key = hashlib.sha256(source.read_bytes()).hexdigest()[:16]
    binary = ROOT / "runs/.linux-vulkan" / ("draw-" + key)
    if not binary.exists():
        binary.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["g++", "-O2", "-std=c++17", source, "-lvulkan", "-o", "draw"], check=True)
        Path("draw").replace(binary)
    return binary


def cameras(scene):
    shots = {}
    for line in Path("shots.txt").read_text().splitlines():
        name, *values = line.split()
        shots[name] = [float(v) for v in values]
    if scene == "curtain":
        shots = {k: shots[k] for k in ("left", "right")}
        shots.update({
            "edge": [12.8, 10.25, -5.9, 8.07, 10.62, .34, .61, .51, -.61, .92, .69, 1, .45, .04, .35, 0],
            "front": [5.1, 12.22, -13.8, .3, 11.45, 0, -.83, .94, -.75, 1.01, .66, 1, .48, .02, .3, 0],
            "entry": [2.3, 3.1, -11.8, -.25, 3.95, 0, .85, .65, -.72, .85, .69, 1, .54, .06, .7, 0],
            "office": [20, 7.1, -34, 0, 15.6, 3, .91, .67, -.54, .58, .68, 1, .4, .04, .6, 0],
        })
    return shots


def job(spec, shots):
    name, width, samples, repeats = spec.split(":")
    w, spp, n = int(width), int(samples), int(repeats)
    if name not in shots:
        raise ValueError("Choose a shot from " + ", ".join(shots))
    a = np.array(shots[name], dtype=float)
    if a[-1] and w != 960:
        raise ValueError("Calibrated stereo uses 960x540")
    a[6:9] /= np.linalg.norm(a[6:9])
    h = w * 9 // 16
    line = " ".join(map(str, [w, h, spp, n, *a[:-1], int(a[-1])]))
    info = dict(name=name, width=w, height=h, samples=spp, repeats=n, eye=xyz(a[:3]), aim=xyz(a[3:6]),
                sun=xyz(a[6:9]), focal=a[9], spin=a[10], exposure=a[11], transmission=a[12],
                overcast=a[13], warm=a[14], calibrated=bool(a[15]), render_ms=[])
    return line, info


def render(args, out):
    started = time.perf_counter()
    optical = args.glass == "optical"
    compile_scene(args.scene)
    shots = cameras(args.scene)
    for camera in shots.values():
        if optical:
            camera[10] = .60  # same world orientation across all presets
        if args.spin is not None:
            camera[10] = args.spin
        if args.transmission is not None:
            camera[12] = args.transmission
    lines, frames = zip(*(job(spec, shots) for spec in args.jobs))
    binary = build()
    compile_shader(optical, args.scene)
    width = textures(optical)
    shutil.copy("geometry.json", out)
    report = dict(scene=args.scene, glass=args.glass, environment_width=width,
                  backend="Vulkan compute / Daylight.compute",
                  prepare_s=time.perf_counter()-started, frames=frames)
    with subprocess.Popen([binary, str(width)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as proc:
        proc.stdin.write("\n".join(lines) + "\n")
        proc.stdin.close()
        for line in proc.stdout:
            key, value = line.strip().split(" ", 1)
            if key == "device":
                report["gpu"] = value
                print(value, flush=True)
                continue
            index, ms = value.split()
            frame = frames[int(index)]
            if key == "warmup":
                frame["warmup_ms"] = float(ms)
            elif key == "render":
                frame["render_ms"].append(float(ms))
                if len(frame["render_ms"]) == frame["repeats"]:
                    frame["median_ms"] = statistics.median(frame["render_ms"])
                    print(frame["name"], frame["width"], frame["samples"], "spp",
                          round(frame["median_ms"], 2), "ms", flush=True)
        if proc.wait():
            raise RuntimeError("Vulkan render failed")
    report["batch_through_readback_files_s"] = time.perf_counter()-started
    for i, f in enumerate(frames):
        begin = time.perf_counter()
        w, h = f["width"], f["height"]
        raw = np.fromfile(f"{i}.raw", "<f4").reshape(h, w, 4)
        if not np.isfinite(raw).all() or len(f["render_ms"]) != f["repeats"]:
            raise ValueError("Invalid GPU output or incomplete measurements")
        bgr = np.clip(raw[::-1, :, 2::-1]*255+.5, 0, 255).astype(np.uint8)
        if bgr.std() < 5:
            raise ValueError("Blank image")
        stem = f"{i:02d}-{f['name']}-{w}-{f['samples']}spp"
        f["file"] = stem + ".png"
        if not cv2.imwrite(str(out / f["file"]), bgr):
            raise OSError("PNG save failed")
        f["convert_and_save_ms"] = (time.perf_counter()-begin)*1000
        (out / (stem+".json")).write_text(json.dumps(f, indent=2))
    report["total_s"] = time.perf_counter()-started
    (out / "report.json").write_text(json.dumps(report, indent=2))
    print(out, flush=True)


def main():
    args = arguments()
    subprocess.run([sys.executable, "-B", "-m", "sim3d.assets",
                    "optics" if args.glass == "optical" else "unity"], check=True, cwd=ROOT)
    out = (args.out or ROOT / "runs" / (datetime.now().strftime("%Y%m%d-%H%M%S-%f") + "-linux-rt")).resolve()
    out.mkdir(parents=True, exist_ok=False)
    (ROOT / "runs").mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=ROOT / "runs") as work:
        prev = Path.cwd()
        try:
            os.chdir(work)
            render(args, out)
        finally:
            os.chdir(prev)


if __name__ == "__main__":
    main()
