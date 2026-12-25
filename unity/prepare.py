"""Stage the Unity Editor project and linear HDR radiance buffers on the Windows volume."""
import os
from pathlib import Path
import shutil
import cv2
import numpy as np

root=Path(__file__).resolve().parent
target=Path(os.environ.get("U","/mnt/e/Unity/Project/UAVGlassLab"))
for name in ("Packages","Assets","ProjectSettings"):
    shutil.copytree(root/name,target/name,dirs_exist_ok=True)
out=target/"Output"
out.mkdir(exist_ok=True)
for source,key in [('unity/zawiszy_czarnego_4k','street'),('empty_warehouse_01_2k','inside')]:
    hdr=root.parent/'assets'/(source+'.hdr')
    dest=out/(key+'.rgba16')
    if dest.exists() and dest.stat().st_mtime>hdr.stat().st_mtime:
        continue
    pixels=cv2.imread(str(hdr),-1)
    size=2048 if key=='inside' else 4096
    assert pixels.shape==(size//2,size,3)
    rgba=cv2.cvtColor(pixels,cv2.COLOR_BGR2RGBA)
    np.clip(rgba,0.,65000.).astype('<f2').tofile(dest)
