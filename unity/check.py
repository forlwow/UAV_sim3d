"""Reject failed GPU dispatches even if the Editor returned success."""
import json
import os
from pathlib import Path
import shutil
import sys

import cv2
import numpy as np
from gallery import build

source=Path(os.environ["U"])/"Output"
dest=Path(sys.argv[1])
shots=[s.split()[-1] for s in (dest/"render.log").read_text().splitlines() if s.startswith("GLASS done ")]
assert len(shots)>=3
geometry=json.loads((source/"geometry.json").read_text())
assert len(geometry["panes"])>=100
for pane in geometry["panes"]:
    corners=np.array([list(p.values()) for p in pane["corners"]])
    normal=np.array(list(pane["normal"].values()))
    assert abs(np.linalg.norm(normal)-1)<1e-5
    assert np.max(abs((corners-corners[0])@normal))<1e-5
shutil.copy2(source/"geometry.json",dest)
for shot in shots:
    params=json.loads((source/(shot+".json")).read_text())
    img=cv2.imread(str(source/(shot+".png")))
    assert img.shape[:2]==(params['height'],params['width']) and img.std()>15,shot
    print(shot,img.shape,round(img.mean(),1),round(img.std(),1))
    for ext in (".png",".json"):
        shutil.copy2(source/(shot+ext),dest)

# Export the ideal, rectified glass geometry independently of appearance and detection.
def xyz(p):
    return np.array([p[k] for k in 'xyz'])
left,right=[json.loads((dest/(k+'.json')).read_text()) for k in ('left','right')]
baseline=xyz(right['eye'])-xyz(left['eye'])
np.testing.assert_allclose(baseline,[.0608450062,0,0],atol=2e-7)
f=left['focal']*left['width']
assert abs(f-838.91728)<.001
origin=xyz(left['eye'])
projected=[]
for pane in geometry['panes']:
    n=xyz(pane['normal'])
    distance=float((origin-xyz(pane['center']))@n)
    if distance<=0:
        continue
    pts=np.stack([xyz(p) for p in pane['corners']])-origin
    if min(pts[:,2])<=0:
        continue
    uv=pts[:,:2]/pts[:,2:]*[f,-f]+[449.5506325,258.5774918]
    if (uv.max(axis=0)<0).any() or (uv.min(axis=0)>=[960,540]).any():
        continue
    disparity=baseline[0]*f/pts[:,2]
    projected.append(dict(id=pane['id'],left_px=uv.tolist(),right_px=(uv-np.stack((disparity,np.zeros(4)),axis=1)).tolist(),
                          normal= n.tolist(),glass_plane_distance_m=distance))
assert projected
manifest=dict(note='Glass mid-plane projection only. Includes partial and occluded panes. No detector input.',
              axes=geometry['axes'],size=[960,540],fx=f,fy=f,cx=449.5506325,cy=258.5774918,baseline_m=float(baseline[0]),
              panes=projected)
(dest/'stereo_truth.json').write_text(json.dumps(manifest,indent=2))
dark,clear=[json.loads((dest/(name+'.json')).read_text()) for name in ('dark','clear')]
assert all(dark[k]==clear[k] for k in dark if k not in ('name','transmission'))
assert dark["transmission"]<clear["transmission"]
assert cv2.absdiff(cv2.imread(str(dest/'dark.png')),cv2.imread(str(dest/'clear.png'))).mean()>1
build(dest)
