"""实体幕墙、压盖、胶条及双目分别求值的玻璃材质。世界坐标单位 m。"""
import math

import cv2
import numpy as np
from panda3d.core import Quat, Shader, Texture

from .assets import ensure
from .residence import Residence, sun_depth
from .world import _Mesh, _aircraft, _texture, _trees

PITCH, RISE, BASE = 1.62, 3.35, 1.85
WIDTH, HEIGHT = 1.50, 2.18
COLS, ROWS = 8, 6


def panorama(name):
    pixels = cv2.imread(str(ensure(name)), cv2.IMREAD_UNCHANGED)
    if pixels is None:
        raise FileNotFoundError(name)
    # 压缩 HDR 亮度，着色器采样后恢复相对辐亮度。
    rgb = np.log1p(np.maximum(0.,pixels[::-1,:,::-1])*12.) * (255./math.log(193))
    tex = _texture(name, np.minimum(rgb,255))
    tex.setWrapV(Texture.WM_clamp)
    return tex


VERT = """#version 130
uniform mat4 p3d_ModelViewProjectionMatrix;
uniform mat4 p3d_ViewMatrixInverse;
in vec4 p3d_Vertex;
in vec4 p3d_Color;
out vec3 tint;
in vec2 p3d_MultiTexCoord0;
out vec3 point;
out vec3 eye;
out vec2 uv;
void main(){
  gl_Position=p3d_ModelViewProjectionMatrix*p3d_Vertex;
  point=p3d_Vertex.xyz;
  tint=p3d_Color.rgb;
  eye=p3d_ViewMatrixInverse[3].xyz;
  uv=p3d_MultiTexCoord0;
}
"""

# 日照方向（沿 -X 的 Y/Z 斜率）、直射强度、色温偏移。阴天只有漫射光。
SUN = {'soft':(.1,1.,0.,0.),'cloud':(.1,1.,0.,-.35),
       'east':(1.26,.62,.88,.65),'noon':(.12,2.4,1.,.08),'west':(-1.32,.45,.82,1.)}

LIGHT = """#version 130
uniform vec4 sun;
uniform vec4 weather;
uniform sampler2D depthMap;
vec3 daylight(vec3 pos,vec3 normal){
  vec2 st=(pos.yz+pos.x*sun.xy+vec2(18,6))/36.;
  float depth=texture(depthMap,st).r*5.-2.;
  float lit=1.-smoothstep(.035,.085,pos.x-depth);
  if(weather.z<.5 || any(lessThan(st,vec2(0.))) || any(greaterThan(st,vec2(1.)))) lit=1.;
  float facing=max(0.,dot(normal,normalize(vec3(-1.,sun.xy))));
  vec3 sky=mix(vec3(1.),vec3(.68,.75,.86),weather.y);
  sky*=1.-sun.z*.31;
  vec3 direct=vec3(1.+sun.w*.34,1.,1.-sun.w*.36);
  return sky+direct*sun.z*lit*facing*.83;
}
"""
FRAG = LIGHT + """
in vec3 tint;
uniform sampler2D courtyard;
uniform sampler2D inside;
uniform vec4 optics;
in vec3 point;
in vec3 eye;
in vec2 uv;
out vec4 result;
vec3 env(sampler2D tex, vec3 dir, float spin){
  dir=normalize(dir);
  vec2 st=vec2(atan(dir.y,dir.x)*0.15915494+spin, asin(clamp(dir.z,-1.,1.))*.31830989+.5);
  return (exp(texture(tex,st).rgb*5.26269)-1.)/12.;
}
float hash(vec2 p){return fract(sin(dot(p,vec2(23.67,91.11)))*1984.123);}
void main(){
  vec2 id=floor(vec2(point.y/1.62+.5, (point.z-1.85)/3.35+.5));
  // 住宅以每格中心分配室内和玻璃扰动，避免在窗格内部出现分界。
  if(weather.z>.5) id.x=(floor(tint.b*255.+.5)/12.-8.)/1.62;
  float rand=hash(id+2.);
  vec2 local=uv-.5;
  vec3 v=normalize(point-eye);
  // 热弯和安装偏角只扰动光学法线，保持四条实体边缘不变。
  vec2 bend=local*(.014+.015*rand)+.004*sin(point.yz*4.1+rand*3.);
  vec3 face=weather.z>.5?normalize(vec3(tint.xy*2.-1.,0.)):vec3(-1.,0.,0.);
  vec3 side=vec3(face.y,-face.x,0.);
  vec2 tilt=bend+vec2(rand-.5,hash(id+4.)-.5)*.016;
  vec3 n=normalize(face+side*tilt.x+vec3(0.,0.,tilt.y));
  vec3 r=reflect(v,n);
  // 用有限距离的环境代理面产生随机位平移改变的反射视差。
  vec3 hit=point+r*(32./max(.08,dot(r,face)));
  vec3 ray=hit-vec3(0,0,2.2);
  vec3 reflection=env(courtyard,ray,optics.z);
  vec3 ghost=env(courtyard,ray+vec3(0.,.065,-.034),optics.z);
  reflection=mix(reflection,ghost,.13);
  vec3 lightDir=normalize(vec3(-1.,sun.xy));
  float glare=pow(max(dot(lightDir,r),0.),190.);
  vec3 tintSun=vec3(1.+sun.w*.35,1.,1.-sun.w*.43);
  reflection=mix(reflection,vec3(.45,.5,.56),weather.y*.44);
  reflection=reflection*mix(vec3(1.),tintSun,sun.z*.55)+sun.z*glare*7.*tintSun;
  float incidence=max(0.,dot(n,-v));
  float fresnel=optics.x+(1.-optics.x)*pow(1.-incidence,5.);
  // 室内影像投到有进深的墙面，百叶距玻璃 22 cm。
  float axial=max(.05,-dot(v,face));
  vec3 wall=point+v*(5./axial);
  vec3 room=env(inside,vec3(5.,dot(wall,side)-4.86*floor(((weather.z>.5?id.x*1.62:dot(point,side))+2.43)/4.86),
                     wall.z-(1.85+3.35*id.y)),.48+.17*hash(vec2(floor(id.x/3.),id.y)));
  room*=vec3(1.05,.97,.88)*(.12+.3*hash(id+9.));
  vec2 blind=local+vec2(dot(v,side),v.z)/axial*vec2(.147,.101);
  if(rand>.61 && blind.y>.38-(rand-.61)*1.95 && abs(blind.x)<.495){
    float stripe=fract(blind.y*52.);
    float slat=smoothstep(.04,.15,stripe)*(1.-smoothstep(.83,.98,stripe));
    room=mix(room,vec3(.215,.202,.177)*(.62+.38*stripe),slat*.9);
  }
  vec3 shade=mix(vec3(.65,.86,.92),vec3(.43,.69,.84),rand);
  vec3 light=reflection*fresnel*shade+room*weather.x*(1.-fresnel)*vec3(.61,.83,.95);
  vec2 border=min(uv,1.-uv);
  light*=.76+.24*smoothstep(0.,.023,min(border.x,border.y));
  light+=vec3(.002,.006,.009);
  if(optics.w>.5){
    float relief=.15*(hash(floor(point.yz*31.))-.5)+.08*(hash(floor(point.yz*85.))-.5);
    light=vec3(.105,.122,.128)*(.9+.2*rand+relief);
  }
  light*=daylight(point,face);
  vec3 mapped=light*optics.y;
  vec3 rgb=pow(mapped/(1.+mapped), vec3(.455));
  result=vec4(rgb,1.);
}
"""


SKY=LIGHT+"""
uniform sampler2D horizon;
in vec3 point;
in vec3 eye;
out vec4 result;
void main(){
  vec3 v=normalize(point-eye);
  vec2 st=vec2(atan(v.y,v.x)*.15915494+.53,asin(v.z)*.31830989+.61);
  vec3 c=(exp(texture(horizon,st).rgb*5.26269)-1.)*.21;
  vec3 sky=.09+pow(c/(1.+c),vec3(.48))*.9;
  sky=mix(sky,vec3(.67,.73,.79),weather.y*.57);
  result=vec4(sky*vec3(1.+sun.w*.08,1.,1.-sun.w*.14),1.);
}
"""

TRIM=LIGHT+"""
in vec3 tint;
in vec3 point;
out vec4 result;
void main(){
  vec3 normal=normalize(cross(dFdx(point),dFdy(point)));
  result=vec4(tint*daylight(point,normal),1.);
}
"""

STONE=LIGHT+"""
in vec3 tint;
in vec3 point;
out vec4 result;
float noise(vec2 p){return fract(sin(dot(p,vec2(45.13,13.74)))*1284.52);}
void main(){
  vec2 p=point.yz;
  float h=mod(p.y,3.35);
  float side=abs(fract(p.x/1.62+.5)-.5);
  float seam=1.-smoothstep(.481,.5,side);
  float shadow=.19*exp(-abs(h-.64)*14.)+.13*exp(-abs(h-3.22)*18.);
  float grain=.051*(noise(floor(p*179.))-.5)+.026*(noise(floor(p*28.))-.5);
  float shade=.995-shadow+grain-.02*noise(floor(p.x*50.)*vec2(1.,2.));
  if(point.z<.01) shade=.85+.14*noise(floor(point.xy*3.))-.36*exp(-abs(point.x)*.8-max(0.,abs(point.y)-13.8));
  vec3 normal=normalize(cross(dFdx(point),dFdy(point)));
  if(weather.z>.5 && point.z>.01) shade=1.+grain*.58-.035*noise(floor(point.xz*3.));
  result=vec4(tint*daylight(point,normal)*shade*(weather.z>.5?1.:.91+.09*seam),1.);
}
"""


class Facade:
    def __init__(self, parent, *_):
        root = parent.attachNewNode('courtyard')
        self.root=root
        self.vehicle=root.attachNewNode('vehicle')
        _aircraft(self.vehicle)
        plaza=panorama('modern_buildings_2_4k.hdr')
        background=_Mesh()
        for i in range(64):
            a,b=i*math.pi/32,(i+1)*math.pi/32
            background.poly([(125*math.cos(u),125*math.sin(u),v) for u,v in
                             [(a,-70),(a,150),(b,150),(b,-70)]],(255,255,255))
        city=background.attach(root,'plaza')
        city.setShader(Shader.make(Shader.SL_GLSL,VERT,SKY))
        city.setShaderInput('horizon',plaza)
        _trees(root)
        self.office=root.attachNewNode('office')
        self.homes=root.attachNewNode('apartments')
        frame, glass, stone = _Mesh(), _Mesh(), _Mesh()
        span=PITCH*(COLS+.5)
        top=ROWS*RISE
        # 玻璃表面 X=0。外侧型材约有 10 cm 出挑，深色密封条贴近玻璃。
        stone.box((4.1,0,top/2),(8.,2*span,top),(124,134,141))
        ground=_Mesh()
        ground.box((0,0,-.12),(174.,174.,.24),(139,143,138))
        for j in range(ROWS):
            z=BASE+j*RISE
            for i in range(-COLS,COLS+1):
                y=i*PITCH
                edge=[(-1,-1),(1,-1),(1,1),(-1,1)]
                glass.poly([(0,y+a*WIDTH/2,z+b*HEIGHT/2) for a,b in edge],(255,255,255),
                           [(0,0),(1,0),(1,1),(0,1)])
                for sign in (-1,1):
                    frame.box((-.014,y+sign*(WIDTH/2+.011),z),(.037,.022,HEIGHT+.044),(22,29,34))
                    frame.box((-.014,y,z+sign*(HEIGHT/2+.011)),(.037,WIDTH,.022),(24,31,35))
                    frame.box((-.043,y,z+sign*(HEIGHT/2+.055)),(.1,PITCH,.066),(166,177,184))
                    frame.box((-.095,y,z+sign*(HEIGHT/2+.034)),(.006,PITCH,.009),(221,224,222))
                for off in (-1,1):
                    start=z+off*1.173
                    end=z+off*RISE/2-.175
                    stone.box((-.018,y,(start+end)/2),(.077,PITCH-.009,abs(end-start)),(159,165,164))
                frame.box((-.057,y,z-1.22),(.14,PITCH,.08),(193,196,190))
                frame.box((-.06,y,z+1.202),(.13,PITCH,.05),(92,99,106))
            for i in range(-COLS,COLS+2):
                y=(i-.5)*PITCH
                frame.box((-.045,y,z),(.11,.076,HEIGHT+.18),(171,182,185))
                frame.box((-.104,y+.032,z),(.009,.009,HEIGHT+.18),(235,237,232))
                frame.box((-.104,y-.035,z),(.009,.005,HEIGHT+.18),(93,104,115))
            frame.box((-.075,0,(j+1)*RISE-.02),(.21,2*span,.095),(203,204,197))
            frame.box((-.07,0,(j+1)*RISE-.105),(.16,2*span,.075),(69,79,86))
        for sign in (-1,1):
            stone.box((-.05,sign*(span+.07),top/2),(.35,.24,top),(186,188,182))
        stone.box((.08,0,top+.12),(.61,2*span+.4,.22),(207,206,199))
        for side in (-1,1):
            y=side*(span+.015)
            for j in range(ROWS):
                z=BASE+j*RISE
                for k in range(4):
                    x=1.35+1.74*k
                    frame.box((x,y,z),(1.49,.06,2.17),(62,84,103))
                    frame.box((x,y+side*.03,z+.33),(1.41,.03,1.43),(89,112,128))
                    frame.box((x,y+side*.03,z-1.1),(1.56,.14,.045),(174,183,186))
                frame.box((4,y,(j+1)*RISE-.02),(8.,.15,.095),(203,204,197))
        self.house=Residence()
        root.setShaderInput('courtyard',plaza)
        root.setShaderInput('inside',panorama('empty_warehouse_01_2k.hdr'))
        stone_shader=Shader.make(Shader.SL_GLSL,VERT,STONE)
        trim_shader=Shader.make(Shader.SL_GLSL,VERT,TRIM)
        glass_shader=Shader.make(Shader.SL_GLSL,VERT,FRAG)
        ground.attach(root,'plaza paving').setShader(stone_shader)
        for node,walls,trim,panes in ((self.office,stone,frame,glass),
                                      (self.homes,self.house.walls,self.house.trim,self.house.glass)):
            walls.attach(node,'walls').setShader(stone_shader)
            trim.attach(node,'frames').setShader(trim_shader)
            panes.attach(node,'glass').setShader(glass_shader)
        self.depths={None:_texture('unshaded',np.full((2,2,3),255,np.uint8),False)}
        self.configure(.45,1,0)

    def configure(self, reflectance, exposure, rotation, opaque=0, home=False, sun='soft', transmit=1.):
        self.home=home
        self.homes.show() if home else self.homes.hide()
        self.office.hide() if home else self.office.show()
        dx,dz,strength,warmth=SUN[sun]
        key=sun if home and strength else None
        if key not in self.depths:
            self.depths[key]=_texture('sun-'+sun,sun_depth(self.house.blocks,dx,dz),False)
        self.root.setShaderInput('depthMap',self.depths[key])
        self.root.setShaderInput('sun',dx,dz,strength,warmth)
        self.root.setShaderInput('weather',float(transmit),float(sun=='cloud'),float(home),0.)
        self.root.setShaderInput('optics',float(reflectance),float(exposure),float(rotation)/360.,float(opaque))

    def set_target(self, target, hidden=False):
        pass

    def set_vehicle(self, xyz, q):
        self.vehicle.setPos(*xyz)
        self.vehicle.setQuat(Quat(q[3],*q[:3]))
