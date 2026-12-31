"""Local GUI for a frozen left frame. The SSH client uses the optional sim environment here."""

import json
import sys

import cv2

from sim3d.window_loop.manual import collect_clicks


if __name__ == "__main__":
    image = cv2.imread(sys.argv[1])
    if image is None or image.shape != (540, 960, 3):
        sys.exit("Expected the original 960 x 540 left PNG")
    print(json.dumps(collect_clicks(image)))
