"""Check the HDRP capture, preserve original RGB and build a self-contained gallery."""
import base64
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import zipfile

import cv2
import numpy as np

TITLES = {
    "facade": "住宅立面", "corner": "转角窗与百叶", "canopy": "树荫下斜视",
    "open": "外开窗", "balcony": "暖光阳台", "high": "柔光俯视",
    "bay": "三联窗", "tower": "整楼",
}


def xyz(point):
    return np.array([point[k] for k in "xyz"])


def embed(path, title, hidden):
    data = subprocess.check_output([
        "ffmpeg", "-v", "error", "-i", str(path), "-frames:v", "1",
        "-c:v", "libwebp", "-quality", "92", "-f", "image2pipe", "-",
    ])
    if data[:4] != b"RIFF" or int.from_bytes(data[4:8], "little") != len(data) - 8:
        raise ValueError("Invalid WebP " + path.name)
    encoded = base64.b64encode(data).decode()
    return f'<img {hidden} alt="{title}" src="data:image/webp;base64,{encoded}">'


def export(dest, log, width, spp, names):
    source = log.parent
    text = log.read_text(encoding="utf-8", errors="replace")
    size = f"{width}x{width * 9 // 16}"
    saved = re.findall(r"^STUDY SAVED (\w+) (\d+x\d+) (\d+) spp instances ([1-9]\d*) ", text, re.M)
    if ("Exiting batchmode successfully" not in text
            or "Direct3D12 DXR True HD" not in text
            or "HDRenderPipelineAsset" not in text
            or text.count("STUDY OIDN RT") != len(names)
            or len(set(names)) != len(names)
            or [(n, s, k) for n, s, k, _ in saved] != [(n, size, str(spp)) for n in names]):
        raise RuntimeError("Incomplete HDRP/DXR run, check " + str(log))
    dest.mkdir(exist_ok=True, parents=True)
    (dest / "render.log").write_text("".join(
        l + "\n" for l in text.splitlines() if l.startswith(("STUDY ", "Exiting batchmode successfully"))
    ))
    panes = json.loads((source / "geometry.json").read_text())["panes"]
    if len(panes) != 198:
        raise ValueError("Unexpected pane count")
    for i, pane in enumerate(panes):
        pts = np.stack([xyz(c) for c in pane["corners"]])
        np.testing.assert_allclose(pts.mean(axis=0), xyz(pane["center"]), atol=1e-5)
        normal = np.cross(pts[1] - pts[0], pts[3] - pts[0])
        np.testing.assert_allclose(normal / np.linalg.norm(normal), xyz(pane["normal"]), atol=1e-5)
        np.testing.assert_allclose((pts - pts[0]) @ xyz(pane["normal"]), 0, atol=1e-5)
        if pane["id"] != i:
            raise ValueError("Unexpected pane id")
    shutil.copyfile(source / "geometry.json", dest / "geometry.json")
    images, hashes = [], set()
    files = ["index.html", "geometry.json", "render.log"]
    for name in names:
        props = json.loads((source / (name + ".json")).read_text())
        basis = np.stack([xyz(props[k]) for k in ("right", "up", "forward")])
        np.testing.assert_allclose(basis @ basis.T, np.eye(3), atol=1e-5)
        if (props["width"], props["height"], props["spp"]) != (width, width * 9 // 16, spp):
            raise ValueError("Unexpected camera metadata for " + name)
        for suffix in (".png", "-raw.png", ".json"):
            filename = name + suffix
            shutil.copyfile(source / filename, dest / filename)
            files.append(filename)
            if suffix.endswith("png"):
                img = cv2.imread(str(dest / filename))
                if img is None or img.shape != (width * 9 // 16, width, 3) or img.std() < 12:
                    raise ValueError(filename)
                hashes.add(hashlib.sha256(img).digest())
        print(name, size, props["light"], spp, "spp", flush=True)
        images.append(embed(dest / (name + ".png"), TITLES[name], "hidden" if images else ""))
    if len(hashes) != 2 * len(names):
        raise ValueError("Duplicate image")
    html = Path(__file__).with_name("gallery.html").read_text()
    html = html.replace("__SIZE__", size.replace("x", " × ")).replace("__SPP__", str(spp))
    (dest / "index.html").write_text(html.replace("__IMAGES__", "\n".join(images)))
    with zipfile.ZipFile(dest / "Unity-HDRP.zip", "w") as z:
        for filename in files:
            z.write(dest / filename, filename)
    print(len(panes), "panes,", len(hashes), "unique RGB frames")


if __name__ == "__main__":
    export(Path(sys.argv[1]), Path(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4]), sys.argv[5].split(","))
