"""Identify the exact stereo inputs sent once to the window experiment host."""

import argparse
import hashlib
import json
from pathlib import Path


def fingerprints(root, cases=None):
    result = {}
    for path in sorted(root.glob("lane?/run_*/pred/*.jsonl")):
        name = path.stem
        if cases and name not in cases:
            continue
        if name in result:
            raise ValueError("duplicate input: " + name)
        job = path.parents[1]
        count = len(path.read_bytes().splitlines())
        digest = hashlib.sha256()
        for i in range(count):
            for side in ("left", "right"):
                img = job / "inputs" / name / side / f"{i:06d}.png"
                digest.update(hashlib.sha256(img.read_bytes()).digest())
        result[name] = {
            "frames": count,
            "image_digest": digest.hexdigest(),
            "source_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        }
    if not result:
        raise ValueError("missing recordings")
    return result


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--dry-run", required=True, action="store_true")
    p.add_argument("root", type=Path)
    print(json.dumps(fingerprints(p.parse_args().root), indent=2))
