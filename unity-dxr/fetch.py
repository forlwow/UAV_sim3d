"""Keep the existing DXR download command available."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sim3d.assets import prepare

if __name__ == "__main__":
    prepare("dxr")
