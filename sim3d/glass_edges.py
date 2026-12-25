"""左图轮廓基线，供 window_seed 连续四角接口离线复现。没有场景或相机参数。"""
import cv2
import numpy as np


def observe(left_bgr, meta):
    return segment(left_bgr)


def segment(left_bgr):
    gray = cv2.cvtColor(left_bgr, cv2.COLOR_BGR2GRAY)
    h, w = gray.shape
    candidates = []
    # 用多档亮度与细边缘寻找深色窗框的外沿，排除裁切、多格合并和内部短横条。
    masks = [cv2.threshold(gray, t, 255, cv2.THRESH_BINARY_INV)[1] for t in (54, 81, 104, 129)]
    masks.append(cv2.Canny(gray, 38, 95))
    for mask in masks:
        contours, _ = cv2.findContours(mask, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
        for c in contours:
            area = cv2.contourArea(c, oriented=True)
            if abs(area) < 1750 or (area > 0 and mask is not masks[-1]):
                continue
            q = cv2.approxPolyDP(c, .014*cv2.arcLength(c, True), True)
            if len(q)!=4 or not cv2.isContourConvex(q) or abs(abs(area)/cv2.contourArea(q)-1)>.06:
                continue
            q = q.reshape(4,2).astype(np.float32)
            if np.min(q)<7 or np.any(q>=[w-7,h-7]):
                continue
            if area < 0:
                q = q[::-1]
            q = np.roll(q,-np.argmin(q.sum(axis=1)),axis=0)
            v = np.roll(q,-1,axis=0)-q
            lengths = np.linalg.norm(v,axis=1)
            if min(lengths)<17 or not .19 < (lengths[0]+lengths[2])/(lengths[1]+lengths[3]) < 1.03:
                continue
            if max(abs(v[1,0]),abs(v[3,0])) > .12*min(lengths[1::2]):
                continue
            if max(abs(v[0,1]),abs(v[2,1])) > .62*max(lengths[::2]):
                continue
            # 优先选择四边都存在明暗跳变的外圈。相邻窗不能合并。
            line = q[:,None,:]+v[:,None,:]*np.linspace(.07,.93,24)[None,:,None]
            inward = np.stack((-v[:,1],v[:,0]),axis=1)/lengths[:,None]
            def sample(delta):
                p = np.rint(line+delta*inward[:,None,:]).astype(int)
                return gray[p[:,:,1],p[:,:,0]].astype(float)
            score = float(np.min(np.median(sample(-2)-sample(.5),axis=1)))
            if score > 14:
                candidates.append((score, q))
    result = []
    for _, q in sorted(candidates,key=lambda x:-x[0]):
        if not any(cv2.pointPolygonTest(p,tuple(map(float,q.mean(axis=0))),False)>=0 for p in result):
            result.append(q)
    return [dict(polygon=p.tolist(),boundary='frame_outer')
            for p in sorted(result[:32],key=lambda p:p[:,0].mean())]


def depth_cue(left, right, item, geometry, rig):
    """比较窗内纹理视差与该位置的框面预测。它也会响应敞开的窗和镜面。"""
    if not geometry.get('plane_distance_m'):
        return dict(kind='no_plane',n=0)
    q = np.array(item['polygon'],np.int32)
    x,y,w,h = cv2.boundingRect(q)
    margin = min(48,x)
    roi = np.s_[y:y+h, x-margin:x+w]
    a,b = (cv2.cvtColor(im[roi], cv2.COLOR_BGR2GRAY) for im in (left,right))
    mask = np.zeros_like(a)
    offset = np.array([x-margin,y])
    cv2.fillConvexPoly(mask, (q-offset).astype(np.int32), 255)
    mask = cv2.erode(mask, np.ones((25,25), np.uint8), borderType=cv2.BORDER_CONSTANT, borderValue=0)
    corners = cv2.goodFeaturesToTrack(a, 100, .015, 7, mask=mask)
    if corners is None:
        return dict(kind='few',n=0)
    opts = dict(winSize=(13,13),maxLevel=1,minEigThreshold=1.e-5)
    end,forward,_ = cv2.calcOpticalFlowPyrLK(a,b,corners,None,**opts)
    back,reverse,_ = cv2.calcOpticalFlowPyrLK(b,a,end,None,**opts)
    delta = (corners-end)[:,0,:]
    valid = ((forward[:,0]>0) & (reverse[:,0]>0) & (np.abs(delta[:,1])<.8)
             & (np.linalg.norm((back-corners)[:,0,:],axis=1)<.75) & (delta[:,0]>-.6))
    p = corners[valid,0,:]+offset
    if len(p)<6:
        return dict(kind='few',n=len(p))
    rays = np.column_stack(((p-[rig.cx,rig.cy])/rig.f,np.ones(len(p))))
    expected = -(rays@geometry['normal_rect'])*rig.f*rig.B/geometry['plane_distance_m']
    further = expected-delta[valid,0] > np.maximum(1.0,.22*expected)
    fraction = float(further.mean())
    return dict(kind='behind' if fraction>=.5 else 'mixed' if fraction>.2 else 'surface',
                n=len(p),further=int(further.sum()))
