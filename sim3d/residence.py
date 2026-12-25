"""住宅立面。以主墙为 X=0，左目朝 +X 时，画面左侧为 +Y。"""
import math
import numpy as np
from .world import _Mesh

RISE = 3.35
FLOORS = 8
PLASTER = (231, 226, 207)
SILL = (191, 190, 176)
ALLOY = (58, 69, 77)
SEAL = (22, 29, 36)


def basis(degrees):
    a = math.radians(degrees)
    return np.array([[math.cos(a), -math.sin(a), 0.],
                     [math.sin(a), math.cos(a), 0.], [0., 0., 1.]])


class Residence:
    def __init__(self):
        self.walls, self.trim, self.glass = _Mesh(), _Mesh(), _Mesh()
        self.panes, self.blocks = [], []
        self.build()
        self.blocks = np.array(self.blocks)
        self.corners = np.array([p[1] for p in self.panes])
        self.normals = np.array([p[2] for p in self.panes])

    def wall(self, pos, size, color=PLASTER):
        self.walls.box(pos, size, color)
        self.blocks.append(np.array(pos) + np.array([-.5,.5])[:,None]*size)

    def pane(self, name, pos, w, h, degrees=0):
        """在窗格自身坐标中造玻璃、四条实框和四角。可绕竖轴开启。"""
        mat = basis(degrees)
        def xyz(x,y,z):
            return np.array(pos) + mat @ [x,y,z]
        def strip(x,y,z,dx,dy,dz,color):
            corners = [xyz(x+a*dx/2,y+b*dy/2,z-dz/2)
                       for a,b in ((-1,-1),(1,-1),(1,1),(-1,1))]
            top = [v+[0,0,dz] for v in corners]
            self.trim.poly(top,color)
            self.trim.poly(corners,color)
            for i in range(4):
                self.trim.poly([corners[i-1],corners[i],top[i],top[i-1]],color)
        normal = -mat[:,0]
        code = (*tuple(127.5*(normal[:2]+1)), round(12*(pos[1]+8)))
        order = ((1,1),(-1,1),(-1,-1),(1,-1))
        self.glass.poly([xyz(0,a*w/2,b*h/2) for a,b in order],code,
                        [(1,1),(0,1),(0,0),(1,0)])
        for side in (-1,1):
            strip(-.012,side*(w/2+.012),0,.041,.024,h+.048,SEAL)
            strip(-.012,0,side*(h/2+.012),.041,w,.024,SEAL)
            strip(.006,side*(w/2+.031),0,.058,.014,h+.076,ALLOY)
            strip(.006,0,side*(h/2+.031),.058,w+.048,.014,ALLOY)
        corners = [xyz(-.0325,a*(w/2+.024),b*(h/2+.024)) for a,b in order]
        self.panes.append((name,corners,normal))

    def row(self, name, x, y, z, width, height, n, degrees=0):
        for i in range(n):
            pos = np.array([x,y,z])+basis(degrees)@[0, width*(.5-(i+.5)/n), 0]
            self.pane(f'{name}-{i+1}',pos,width/n-.078,height-.078,degrees)

    def build(self):
        wall,cap = self.wall,self.trim.box
        top = FLOORS*RISE
        wall((4.3,0,top/2),(7.,14.,top),(182,182,172))
        # 入口两侧立柱和内退玻璃门。
        for y in (6.72,3.36,0,-3.36,-6.72):
            wall((-.12,y,1.64),(.85,.55,3.28),(202,200,186))
        for i,y in enumerate((5.04,1.68,-1.68,-5.04)):
            self.row(f'1F-door{i}',.42,y,1.36,2.84,2.64,2)
            self.row(f'1F-top{i}',.42,y,2.96,2.84,.56,2)
            for sign in (-1,1):
                cap((.33,y+sign*.105,1.32),(.04,.031,.55),(195,202,200))
        for floor in range(1,FLOORS):
            base = floor*RISE
            z = base+1.85
            prefix = f'{floor+1}F'
            # 实体墙以开口分段搭建，保留窗洞进深。
            for y,w in ((6.77,.46),(2.66,.58),(.36,.68),(-3.02,.60),(-6.86,.28)):
                wall((.36,y,base+RISE/2),(.94,w,RISE))
            # 凹阳台、半高女儿墙、压顶和上层挑板。
            wall((-.51,4.745,base+.06),(2.45,4.48,.2))
            wall((-.65,4.745,base+RISE-.075),(2.19,4.48,.15),(204,200,184))
            wall((-1.61,4.75,base+.57),(.20,4.44,.93))
            wall((-.86,6.88,base+.57),(1.52,.2,.93))
            cap((-1.64,4.75,base+1.06),(.265,4.5,.06),ALLOY)
            wall((.47,4.745,base+2.985),(.47,3.59,.38))
            self.row(prefix+'-balcony',.29,4.745,base+1.91,3.59,1.73,3)
            self.row(prefix+'-low',.29,4.745,base+.62,3.59,.83,3)
            # 独立窄窗，每三层设置一扇外开窗。开启后框和玻璃共同旋转。
            for dz,ht in ((.523,1.046),(3.0,.70)):
                wall((.36,1.535,base+dz),(.94,1.67,ht))
            for y in (.86,2.21):
                wall((.36,y,z),(.94,.32,1.61))
            cap((-.135,1.535,z-.828),(.32,1.18,.071),SILL)
            if floor%3==2:
                a=37
                pos=np.array([0.,1.03,z])+basis(a)@[0,.505,0]
                self.pane(prefix+'-open',pos,.932,1.52,a)
                wall((.67,1.535,z),(.06,1.04,1.60),(28,34,41))
            else:
                self.pane(prefix+'-small',(0,1.535,z),.932,1.52)
            # 中段凸出组合窗，上部亮窗与下部推拉扇各为独立玻璃。
            for dz,ht in ((.47,.94),(3.05,.60)):
                wall((.35,-1.35,base+dz),(.92,2.74,ht))
            wall((-.18,-1.35,z-.98),(.82,2.96,.18),SILL)
            wall((-.18,-1.35,z+.985),(.79,2.96,.16))
            for y in (-2.67,-.03):
                wall((-.21,y,z),(.62,.10,1.82))
            self.row(prefix+'-grid',-.48,-1.35,z-.21,2.54,1.38,3)
            self.row(prefix+'-vent',-.48,-1.35,z+.69,2.54,.42,3)
            # 右侧包角玻璃窗，正面与两侧朝向不同。
            for dz,ht in ((.48,.96),(2.60+.375,.75)):
                wall((.05,-5.16,base+dz),(2.34,3.68,ht))
            for dz in (-.9,.76):
                cap((-1.10,-5.16,z+dz),(.145,3.7,.073),ALLOY)
            self.row(prefix+'-corner',-1.08,-5.16,z-.07,3.59,1.63,4)
            for sign in (-1,1):
                self.row(prefix+('-right' if sign<0 else '-left'),-.606,-5.16+sign*1.795,
                         z-.07,.98,1.63,1,-sign*90)
            cap((-.18,-.03,base),(.30,6.64,.09),SILL)
        wall((.08,0,top+.1),(2.48,14.48,.24))
        cap((.05,0,top+.25),(2.64,14.65,.08),ALLOY)
        wall((3.7,.2,top+.69),(5.7,10.,1.38),(208,207,190))
        cap((3.7,.2,top+1.41),(6.,10.25,.09),SILL)

    def visible(self, eye):
        """射线与实墙、挑板、栏板相交时，排除被遮挡的四角。"""
        delta=self.corners-eye
        front=(delta[:,0]*self.normals).sum(axis=1)<-.001
        rays=delta[front]
        safe=np.where(abs(rays)<1e-10,1e-10,rays)
        times=(self.blocks[None,None,:,:,:]-eye)/safe[:,:,None,None,:]
        lo=np.minimum(times[:,:,:,0],times[:,:,:,1]).max(axis=-1)
        hi=np.maximum(times[:,:,:,0],times[:,:,:,1]).min(axis=-1)
        blocked=(np.maximum(lo,0)<np.minimum(hi,.99998)).any(axis=(1,2))
        return np.flatnonzero(front)[~blocked]


def sun_depth(blocks, dy, dz, resolution=1536):
    """沿 (-1,dy,dz) 投影实墙深度，玻璃不投影。XY 纹理覆盖立面横向和高度。"""
    depth=np.full((resolution,resolution),3.,np.float32)
    step=36./resolution
    for low,high in blocks:
        x0,y0,z0=low
        x1,y1,z1=high
        if x0>2:
            continue
        def span(a,b,k,offset):
            i=math.floor((a+min(x0*k,x1*k)+offset)/step)
            j=math.ceil((b+max(x0*k,x1*k)+offset)/step)
            return max(0,i),min(resolution,j)
        a,b=span(y0,y1,dy,18)
        c,d=span(z0,z1,dz,6)
        if a>=b or c>=d:
            continue
        u=(np.arange(a,b)+.5)*step-18
        v=(np.arange(c,d)[:,None]+.5)*step-6
        near=np.maximum(x0,np.maximum((u-(y1 if dy>0 else y0))/dy,(v-z1)/dz))
        far=np.minimum(x1,np.minimum((u-(y0 if dy>0 else y1))/dy,(v-z0)/dz))
        np.minimum(depth[c:d,a:b],np.where(near<far,near,3.),out=depth[c:d,a:b])
    return np.repeat(np.clip((depth+2)*51.,0,255).astype('uint8')[:,:,None],3,axis=2)
