"""只读的幕墙观测场景。渲染、左图候选、上游双目测量和独立评分。"""
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from io import BytesIO
import json
import math
import multiprocessing
import signal
import threading
import zipfile

import cv2
import numpy as np

from .source import Source
from .renderer import Renderer
from .inspect_scene import jpeg
from .glass_edges import segment, depth_cue

LIMITS = dict(d=(1.5,18), angle=(-55,55), shift=(-8,8), z=(.5,26),
              yaw=(-35,35), opaque=(0,1), transmit=(0,100), reflect=(0,95), light=(30,240), spin=(-180,180))
DEFAULT = dict(d=5.5, angle=0, shift=0, z=5.2, yaw=0, opaque=0, reflect=50, light=130, spin=0, transmit=100, building='office', sun='soft')


# 观察点只决定机位。切换窗型时保留日照和光学参数。
VIEWS = dict(block=dict(d=15,z=8.55,angle=12), balcony=dict(shift=4.75,z=5.35),
             small=dict(shift=1.55), open=dict(shift=1.55,z=8.55),
             grid=dict(shift=-1.35), corner=dict(shift=-5.8,angle=30),
             lobby=dict(shift=1.70,z=1.65), office={})


def validate(params):
    if not isinstance(params,dict):
        raise ValueError('场景参数必须为对象')
    params=dict({'transmit':100,'building':'office','sun':'soft'},**params)
    if params.keys()!=DEFAULT.keys():
        raise ValueError('请提供完整的机位和玻璃参数')
    for key, (low, high) in LIMITS.items():
        value = params[key]
        if type(value) not in (int,float) or not low <= value <= high:
            raise ValueError(f'{key} 需在 {low} 至 {high} 之间')
    if params['building'] not in ('office','home') or params['sun'] not in ('soft','cloud','east','noon','west'):
        raise ValueError('楼型或日照类型无效')
    if params['building']=='home' and params['d']<2:
        raise ValueError('住宅机位距主墙至少 2 米，避免进入阳台')
    if params['opaque'] not in (0,1):
        raise ValueError('材质选择无效')
    return params.copy()


def reference(rig, pose, house=None):
    from .facade import BASE, RISE, PITCH, WIDTH, HEIGHT, COLS, ROWS
    # 真值单独计算，使用黑色压框外侧四角。玻璃位于 X=0，二者相距 32.5 mm。
    result = []
    if house is not None:
        eye=pose[:3,3]
        for k in house.visible(eye):
            name,pts,normal=house.panes[k]
            cam=(house.corners[k]-eye)@pose[:3,:3]@rig.R1.T
            if np.min(cam[:,2])<=0:
                continue
            uv=cam[:,:2]/cam[:,2:]*rig.f+[rig.cx,rig.cy]
            if np.all(uv>=7) and np.all(uv<np.array(rig.size)-7):
                distance=float((eye-pts[0])@normal)
                result.append(dict(id=name,polygon=uv.tolist(),reference_m=distance,
                                   glass_m=distance+.0325,normal=normal.tolist()))
        return result
    for j in range(ROWS):
        for i in range(-COLS,COLS+1):
            pts = np.array([[-.0325,i*PITCH+a*(WIDTH/2+.022),BASE+j*RISE+b*(HEIGHT/2+.022)]
                            for a,b in ((1,1),(-1,1),(-1,-1),(1,-1))])
            cam = (pts-pose[:3,3])@pose[:3,:3]@rig.R1.T
            if np.min(cam[:,2]) <= 0:
                continue
            uv = cam[:,:2]/cam[:,2:]*rig.f+[rig.cx,rig.cy]
            if np.all(uv>=7) and np.all(uv<np.array(rig.size)-7):
                result.append(dict(id=f'{j+1}F-{i+COLS+1:02d}',polygon=uv.tolist(),
                                   reference_m=float(-pose[0,3]-.0325),glass_m=float(-pose[0,3])))
    return result


def score(items, truth):
    """凸四边形一对一匹配。仅作评分，不能用来提供检测输入或补角。"""
    pairs=[]
    for i,item in enumerate(items):
        a=np.array(item['polygon'],np.float32)
        for j,target in enumerate(truth):
            b=np.array(target['polygon'],np.float32)
            overlap=cv2.intersectConvexConvex(a,b)[0]
            iou=overlap/(cv2.contourArea(a)+cv2.contourArea(b)-overlap)
            if iou>=.5:
                pairs.append((iou,i,j))
    used=set()
    for iou,i,j in sorted(pairs,reverse=True):
        if j in used or 'id' in items[i]:
            continue
        used.add(j)
        q=np.array(items[i]['polygon'])
        err=np.linalg.norm(q-truth[j]['polygon'],axis=1)
        items[i].update(id=truth[j]['id'],reference_m=truth[j].get('reference_m'),iou=round(iou,3),corner_px=round(float(err.mean()),2))
    return len(used)


class FacadeRenderer(Renderer):
    def outside(self,sample,view):
        # 固定在建筑外侧，保留完整立面和虚拟机体位置。
        cam=self.external[2]
        if self.world.home:
            cam.setPos(-38,-28,11.5)
            cam.lookAt(0.,0.,13.8)
            return
        cam.setPos(-36,-20,11.3)
        cam.lookAt(0.,-1.,10.)


def calibration(rig):
    return dict(size=list(rig.size),fx=rig.f,fy=rig.f,cx=rig.cx,cy=rig.cy,
                baseline=rig.B,R1=rig.R1.tolist())


def write_pair(z,row,prefix,pair):
    for key,im in zip(('left','right'),pair):
        name=f'{prefix}-{key}.png'
        ok,raw=cv2.imencode('.png',im,[cv2.IMWRITE_PNG_COMPRESSION,1])
        if not ok:
            raise RuntimeError('无法编码双目图像')
        z.writestr(name,raw.tobytes())
        row[key]=name


class GlassLab:
    def __init__(self, repo, backend='auto'):
        from .facade import Facade
        cv2.setNumThreads(1)
        self.src=Source(repo,'interactive')
        self.src.center=np.array([0.,0.,5.2])
        self.renderer=FacadeRenderer(self.src,backend=backend,world_factory=Facade)
        self.rig=self.src.rig

    def capture(self, p, t=0., overview=True):
        angle=math.radians(p['angle'])
        eye=np.array([-p['d'],p['shift']-p['d']*math.tan(angle),p['z']])
        yaw=p['angle']+p['yaw']
        offset=np.array(self.src.sample([0.,0.,0.],yaw)['pose'])[:3,3]
        sample=self.src.sample(eye-offset,yaw,t)
        sample['target']=[0.,p['shift'],p['z']]
        self.renderer.world.configure(p['reflect']/100,p['light']/100,p['spin'],p['opaque'],
                                      p['building']=='home',p['sun'],p['transmit']/100)
        pair, ext=self.renderer.render(sample,overview)
        return pair,ext,np.asarray(sample['pose'])

    def observe(self, p):
        (left,right),ext,pose=self.capture(p)
        result=self.measure(p,left,right,pose)
        result['images']=[jpeg(im) for im in (left,right,ext)]
        return result

    def measure(self,p,left,right,pose):
        from vb09.perception.window.plugin import WindowDetector
        from vb09.perception.window.config import WindowConfig
        items=segment(left.copy())
        # 每个单格独立复核，不向双目算法提供窗宽、窗格编号或平面数据。
        for item in items:
            det=WindowDetector(self.rig,WindowConfig(),lambda im:[item])
            fr=det.process(left,right,1.,T_WC=pose)
            state=fr.dbg['window']
            item.update(cue=depth_cue(left,right,item,state,self.rig),stage=fr.stage, distance=state.get('plane_distance_m'),
                        matches=state.get('matches'),spread=state.get('spread_m'))
        truth=reference(self.rig,pose,self.renderer.world.house if p["building"]=="home" else None)
        count=score(items,truth)
        return dict(ok=True,sim=True,approach_allowed=False,params=p,truth=truth,items=items,
                    matched=count,reference_m=p['d']-.0325 if p['building']=='office' else None)

    def clip(self,p):
        rig=self.rig
        camera=calibration(rig)
        data=BytesIO()
        frames,truth=[],[]
        with zipfile.ZipFile(data,'w') as z:
            for i in range(20):
                t=i*.1
                # 轻微横移和升降避免把同一张静态照片当成连续复核。
                params=dict(p,shift=p['shift']+.035*math.sin(t*3),z=p['z']+.018*math.sin(t*5))
                pair,_,pose=self.capture(params,t,False)
                row=dict(seq=i+1,t_cap=100.+t,T_WC=pose.tolist(),waypoint_id='glass',sector_index=0)
                write_pair(z,row,f'{i:03d}',pair)
                frames.append(row)
                truth.append(dict(seq=i+1,panes=reference(rig,pose,self.renderer.world.house if p["building"]=="home" else None)))
            z.writestr('clip.json',json.dumps(dict(camera=camera,frames=frames),allow_nan=False))
            z.writestr('truth.json',json.dumps(dict(scene=p,frames=truth,**(dict(frame_outer_m=p['d']-.0325,
                        glass_m=p['d']) if p['building']=='office' else dict(main_wall_m=p['d']))),allow_nan=False))
        return data.getvalue()


_lab=None


def _run(repo,backend,params,clip):
    global _lab
    if _lab is None:
        # 由服务主进程处理 Ctrl+C，并通过执行器正常关闭渲染子进程。
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        _lab=GlassLab(repo,backend)
    return _lab.clip(params) if clip else _lab.observe(params)


class GlassService:
    """延迟启动的独立子进程。让 Panda3D 的上下文始终属于同一个主线程。"""
    def __init__(self,repo,backend):
        self.repo,self.backend=repo,backend
        self.lock=threading.Lock()
        self.worker=None

    def close(self):
        if self.worker:
            self.worker.shutdown(wait=True)
            self.worker=None

    def get(self,params,clip=False):
        params=validate(params)
        with self.lock:
            if not self.worker:
                self.worker=ProcessPoolExecutor(1,mp_context=multiprocessing.get_context('spawn'))
            try:
                return self.worker.submit(_run,self.repo,self.backend,params,clip).result(timeout=45)
            except BrokenProcessPool as exc:
                self.close()
                raise RuntimeError('玻璃场景进程已退出，请重试') from exc
