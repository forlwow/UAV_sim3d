"""Build a private Linux stereo scene in the caller's temporary working directory."""
import sys
from pathlib import Path

from run import build
from prepare import compile_scene, compile_shader, textures


if __name__ == "__main__":
    if sys.argv[1:] != ["--dry-run"] or any(Path.cwd().iterdir()):
        raise SystemExit("Expected --dry-run in an empty temporary directory")
    compile_scene("residence", closed_48=True)
    compile_shader(True, "residence", dynamic=True)
    binary = build()
    textures(True)
    Path("binary.path").write_text(str(binary))
