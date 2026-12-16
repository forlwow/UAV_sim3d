"""Procedural stadium. Metres, z up, aircraft x forward and y left.

No external art, network access, or camera-dependent geometry. Lighting is baked
into vertex colours, so stereo cameras share the same shading on software and GPU.
"""
import math
import random

import cv2
import numpy as np
from panda3d.core import (Fog, Geom, GeomNode, GeomTriangles, GeomVertexData, GeomVertexFormat,
                         GeomVertexWriter, Quat, Texture, TransparencyAttrib)


PI = math.pi
TAU = math.tau
WHITE = (255, 255, 255)
# The source model reports z=0 at rest. Its lens is 11.5 cm below that origin.
GROUND_Z = -.13
SUN_X, SUN_Y = -.31, -.55


def _tint(c, factor):
    return tuple(min(255, ch * factor) for ch in c)


def _texture(name, pixels, repeat=True):
    """Rows are bottom to top. Panda3D stores uncompressed RGB in BGR order."""
    h, w, _ = pixels.shape
    tex = Texture(name)
    tex.setup2dTexture(w, h, Texture.T_unsigned_byte, Texture.F_rgb8)
    tex.setRamImage(np.ascontiguousarray(pixels[:, :, ::-1], dtype=np.uint8).tobytes())
    tex.setMagfilter(Texture.FT_linear)
    tex.setMinfilter(Texture.FT_linear_mipmap_linear)
    if not repeat:
        tex.setWrapU(Texture.WM_clamp)
        tex.setWrapV(Texture.WM_clamp)
    return tex


class _Mesh:
    """Batch same-material geometry without a scene graph node per leaf or frame."""
    def __init__(self):
        self.data = GeomVertexData('mesh', GeomVertexFormat.getV3c4t2(), Geom.UH_static)
        self.pos, self.col, self.uv = (GeomVertexWriter(self.data, k)
                                       for k in ('vertex', 'color', 'texcoord'))
        self.indices = GeomTriangles(Geom.UH_static)
        self.indices.setIndexType(Geom.NT_uint32)
        self.n = 0

    def poly(self, points, color, uv=None):
        i = self.n
        for j, point in enumerate(points):
            self.pos.addData3f(*point)
            r, g, b = color[j] if isinstance(color[0], tuple) else color
            self.col.addData4f(r / 255., g / 255., b / 255., 1.)
            self.uv.addData2f(*(uv[j] if uv else (0., 0.)))
        for j in range(1, len(points)-1):
            self.indices.addVertices(i, i+j, i+j+1)
        self.n += len(points)

    def box(self, center, size, color):
        a, b, c = center
        u, v, w = (l / 2 for l in size)
        lo = [(a-u, b-v, c-w), (a+u, b-v, c-w), (a+u, b+v, c-w), (a-u, b+v, c-w)]
        hi = [(x, y, c+w) for x, y, _ in lo]
        self.poly(hi, _tint(color, 1.1))
        self.poly(lo, _tint(color, .56))
        for k, f in enumerate((1., .74, .68, .88)):
            self.poly((lo[k], lo[(k+1) % 4], hi[(k+1) % 4], hi[k]), _tint(color, f))

    def ellipse(self, x, y, z, u, v, color, n=24):
        self.poly([(x+u*math.cos(i*TAU/n), y+v*math.sin(i*TAU/n), z) for i in range(n)], color)

    def attach(self, parent, name, tex=None):
        self.indices.closePrimitive()
        g = Geom(self.data)
        g.addPrimitive(self.indices)
        node = GeomNode(name)
        node.addGeom(g)
        path = parent.attachNewNode(node)
        path.setTwoSided(True)
        if tex is not None:
            path.setTexture(tex)
        return path


def _noise(rng, nx, ny, w, h):
    # Periodic cubic upsampling avoids seams along the panorama and tiled grass.
    a = rng.standard_normal((ny, nx), dtype=np.float32)
    return cv2.resize(np.pad(a, 2, mode='wrap'), ((nx+4)*w//nx, (ny+4)*h//ny),
                      interpolation=cv2.INTER_CUBIC)[2*h//ny:2*h//ny+h, 2*w//nx:2*w//nx+w]


def _sky(parent):
    # A cylindrical panorama with smooth, multi-scale cloud density.
    h, w = 512, 2048
    rng = np.random.default_rng(303)
    z = np.linspace(0., 1., h, dtype=np.float32)[:, None]
    cloud = np.zeros((h, w), np.float32)
    for k, strength in [(1, 1.), (2, .55), (4, .29), (8, .14), (16, .07), (32, .035)]:
        cloud += strength * _noise(rng, 32*k, 8*k, w, h)
    gradient = np.minimum(1., 1.-np.exp(-3.9*z))
    blue = (1.-gradient)*np.array([221, 237, 241]) + gradient*np.array([58, 134, 203])
    opacity = (np.clip((cloud-.2)*.85, 0., 1.)*np.clip(10*z, 0., 1.)
               * np.clip(4.5-6*z, 0., 1.))[:, :, None]
    clouds = np.clip(237 + 10*cloud, 223, 255)[:, :, None]
    pixels = blue[:, None, :] * (1.-opacity) + clouds * opacity
    mesh = _Mesh()
    for k in range(80):
        a, b = TAU*k/80., TAU*(k+1)/80.
        for j in range(12):
            v, u = j/12., (j+1)/12.
            def point(angle, s):
                latitude = s*PI/2-.04
                r = 170*math.cos(latitude)
                return r*math.cos(angle), r*math.sin(angle), 170*math.sin(latitude)
            mesh.poly((point(a, v), point(b, v), point(b, u), point(a, u)), WHITE,
                      ((k/80, v), ((k+1)/80, v), ((k+1)/80, u), (k/80, u)))
    obj = mesh.attach(parent, 'sky', _texture('daylight', pixels, False))
    obj.setBin('background', 0)
    obj.setDepthWrite(False)


def _grass(parent):
    # Fine blades, mower stripes and broad tonal variation. All are mipmapped.
    n = 1024
    rng = np.random.default_rng(198)
    tone = rng.normal(0., 14., (n, n)).astype(np.float32)
    for side, s in [(8, 4.), (32, 3.), (128, 4.), (512, 6.)]:
        tone += s*_noise(rng, side, side, n, n)
    tone += 4.*np.tanh(6.*np.sin(np.arange(n)[None, :]*4*PI/n))
    pixels = np.clip([101, 148, 74] + tone[:, :, None]*[1., 1., .76], 0, 255)
    tex = _texture('cut turf', pixels)
    tex.setAnisotropicDegree(4)
    mesh = _Mesh()
    for i in range(-10, 10):
        for j in range(-10, 10):
            x, y = i*12, j*12
            corners = [(x, y, 0), (x+12, y, 0), (x+12, y+12, 0), (x, y+12, 0)]
            cols = [((229+16*math.sin(a*.16+b*.3)), 235+16*math.sin(a*.27+b*.2), 234)
                    for a, b, _ in corners]
            mesh.poly(corners, cols, ((0, 0), (1, 0), (1, 1), (0, 1)))
    mesh.attach(parent, 'pitch', tex)
    paint = _Mesh()
    for r, width, z, col in [(5.8, .085, .003, (221, 226, 194)), (1.0, .055, .004, WHITE)]:
        for i in range(112):
            def arc(k, radius):
                angle = k*TAU/112
                return radius*math.cos(angle), radius*math.sin(angle), z
            paint.poly((arc(i, r), arc(i+1, r), arc(i+1, r+width), arc(i, r+width)), col)
    for p, size in [((0, 0, .002), (53, .08, .002)), ((-26, 0, .002), (.09, 62., .002)),
                    ((26, 0, .002), (.09, 62., .002))]:
        paint.box(p, size, (216, 224, 193))
    for s in (-1, 1):
        paint.box((0, s*31., .003), (52, .09, .002), (216, 224, 193))
        for i in range(5):
            x, y = s*(30.6+i*1.25), s*(35+i*1.25)
            paint.box((x, 0, .004), (1.25, 68.75, .003), (183, 111, 89))
            paint.box((x-.60*s, 0, .007), (.052, 68.75, .002), (232, 227, 208))
            paint.box((0, y, .004), (72.45, 1.25, .003), (184, 112, 92))
            paint.box((0, y-.58*s, .007), (72.4, .05, .002), (232, 227, 208))
    paint.attach(parent, 'athletics markings')


def _hoop(parent, height):
    """Printed band with a clear 1.20 m bore. Local -Y faces the observer."""
    n = 1024
    # Rectangle coordinates are continuous in the plane of the printed fabric.
    z, x = np.ogrid[-.81:.81:complex(n), -.81:.81:complex(n)]
    colors = np.array([[183, 23, 61], [219, 42, 46], [243, 135, 29], [243, 202, 34],
                       [166, 192, 72], [54, 144, 189], [26, 80, 172]])
    palette = np.stack([np.interp(x[0], [-.81, -.32, -.13, .025, .15, .29, .52], ch)
                        for ch in colors.T], axis=1)
    pixels = np.tile(palette[None, :, :], (n, 1, 1)).astype(np.uint8)
    checker = (np.floor(x/.058)+np.floor(z/.058)) % 2 == 0
    pixels[checker & (np.abs(z) < .49)] = [244, 244, 239]
    # Draw a small white quadrotor emblem on the lower section, clear of the paper.
    for s in (-1, 1):
        for t in (-1, 1):
            pos = (512+24*s, 77+15*t)
            cv2.line(pixels, (512, 77), pos, (249, 249, 232), 4, cv2.LINE_AA)
            cv2.ellipse(pixels, pos, (13, 7), 0, 0, 360, (249, 249, 232), 3, cv2.LINE_AA)
    # Each glyph follows the arc. Letters are decorative parts of the print.
    for i, glyph in enumerate('UAV RACING'):
        a = (i-4.5)*.109
        x, z = int(512 + 443*math.sin(a)), int(512 + 443*math.cos(a))
        tile = np.zeros((76, 76), dtype=np.uint8)
        size = cv2.getTextSize(glyph, cv2.FONT_HERSHEY_DUPLEX, 1.3, 3)[0]
        cv2.putText(tile, glyph, (38-size[0]//2, 38-size[1]//2), cv2.FONT_HERSHEY_DUPLEX,
                    1.3, 255, 3, cv2.LINE_AA, True)
        tile = cv2.warpAffine(tile, cv2.getRotationMatrix2D((38, 38), math.degrees(a), 1.), (76, 76))
        region = pixels[z-38:z+38, x-38:x+38]
        region[cv2.dilate(tile, np.ones((5, 5), np.uint8)) > 128] = [248, 247, 225]
        region[tile > 128] = [32, 46, 86]
    band, frame = _Mesh(), _Mesh()
    for i in range(180):
        def pt(k, r, y):
            a = k*TAU/180.
            return math.cos(a)*r, y, math.sin(a)*r
        q = (pt(i, .6, 0.), pt(i+1, .6, 0.), pt(i+1, .787, 0.), pt(i, .787, 0.))
        band.poly(q, WHITE, [(.5+p[0]/1.62, .5+p[2]/1.62) for p in q])
        for a, b, r, s, col in [(-.005, -.005, .787, .806, (29, 37, 48)),
                                  (-.005, .025, .806, .806, (18, 26, 36)),
                                  (.025, .025, .806, .787, (24, 32, 46)),
                                  (.0, .008, .60, .60, (59, 67, 77))]:
            frame.poly((pt(i, r, a), pt(i+1, r, a), pt(i+1, s, b), pt(i, s, b)), col)
    band.attach(parent, 'printed fabric', _texture('race stripes', pixels, False))
    for side in (-1., 1.):
        x = side*.75
        frame.box((x, .045, -height*.49), (.032, .034, height*1.02), (59, 74, 79))
        frame.box((x, .045, -height+.025), (.085, .83, .05), (51, 64, 64))
        for y in (-.34, .42):
            frame.box((x, y, -height+.044), (.089, .065, .083), (219, 177, 65))
        for z0 in (-.33, -.17):
            frame.box((x, .016, z0), (.053, .072, .022), (38, 42, 52))
    frame.attach(parent, 'ring supports')


def _paper(parent, diameter):
    # One two-sided card. The printed circle lies exactly on the reference plane.
    half_w, half_h = .226, .181
    paper = _Mesh()
    paper.poly([(-half_w, .001, -half_h), (half_w, .001, -half_h),
                (half_w, .001, half_h), (-half_w, .001, half_h)], (238, 238, 235))
    paper.poly([(diameter*.5*math.cos(k*TAU/128), 0., diameter*.5*math.sin(k*TAU/128))
                for k in range(128)], (168, 38, 45))
    return paper.attach(parent, 'printed card')


def _aircraft(parent):
    dark = (41, 53, 64)
    trim = (240, 162, 43)
    m = _Mesh()
    m.box((0, 0, 0), (.24, .13, .094), dark)
    m.box((-.022, 0, .065), (.19, .116, .048), (222, 227, 222))
    m.box((-.018, 0, .092), (.158, .044, .007), trim)
    m.box((-.061, 0, .098), (.036, .12, .006), (63, 76, 85))
    for i in range(4):
        m.box((-.08+i*.029, 0., -.052), (.015, .139, .012), (53, 72, 78))
    m.box((-.125, 0, .018), (.022, .077, .035), (28, 34, 40))
    for i in range(5):
        m.box((-.137, .011*(i-2), .021), (.007, .005, .01), (58, 206, 169))
    for i in range(3):
        m.box((-.12, .01*(i-1), .068), (.012, .005, .023), (70, 83, 86))
    m.box((.056, 0, .100), (.015, .114, .01), (52, 68, 87))
    m.box((.12, 0, -.03), (.041, .127, .045), (21, 32, 43))
    for s in (-1, 1):
        m.box((.14, s*.0304, -.03), (.015, .026, .026), (65, 85, 95))
        m.box((.149, s*.0304, -.03), (.005, .017, .017), (13, 27, 41))
        for u in (-.062, .062):
            m.box((u, .056*s, -.074), (.015, .014, .064), dark)
        m.box((0, .056*s, -.104), (.172, .019, .012), (52, 68, 89))
        m.box((-.106, .052*s, .061), (.01, .01, .084), (62, 78, 88))
        m.box((-.106, .052*s, .102), (.013, .013, .011), trim)
        for t in (-1, 1):
            x, y = .15*s, .15*t
            m.box((x, y, .01), (.04, .04, .061), dark)
            m.box((x, y, .045), (.026, .026, .013), trim)
            m.box((.1*s, .102*t, 0), (.036, .11, .026), dark)
            m.box((.10*s, .075*t, .017), (.04, .023, .009), trim)
            m.box((.136*s, .15*t, .007), (.048, .035, .016), dark)
            m.box((x, y, -.012), (.239, .013, .009), (67, 78, 83))
            m.box((x, y, -.012), (.013, .239, .009), (67, 78, 83))
            m.box((x, y, .056), (.012, .012, .009), (113, 113, 109))
            for i in range(40):
                def p(k, r, z):
                    return x+r*math.cos(TAU*k/40), y+r*math.sin(TAU*k/40), z
                m.poly((p(i, .13, .052), p(i+1, .13, .052), p(i+1, .122, .052), p(i, .122, .052)),
                       trim if (s > 0 and (i < 4 or i > 36)) or (s < 0 and 16 < i < 24) else (75, 94, 109))
                m.poly((p(i, .13, .052), p(i+1, .13, .052), p(i+1, .13, .012), p(i, .13, .012)),
                       _tint(dark, .92-.36*math.sin(TAU*i/40)))
                if (s > 0 and (i < 4 or i > 36)) or (s < 0 and 16 < i < 24):
                    m.poly((p(i, .1305, .047), p(i+1, .1305, .047), p(i+1, .1305, .037),
                            p(i, .1305, .037)), trim if s > 0 else (44, 184, 174))
            for blade in (0, 1, 2):
                a = blade*TAU/3 + x*13 + y*6
                def b(u, v):
                    return x+u*math.cos(a)-v*math.sin(a), y+u*math.sin(a)+v*math.cos(a), .039
                m.poly((b(.01, .004), b(.055, .015), b(.117, .002), b(.11, -.01), b(.022, -.01)),
                       (55, 74, 82))
    m.attach(parent, 'airframe')


def _heading(n):
    if math.hypot(n[0], n[1]) < 1e-7:
        raise ValueError('Gate must have a horizontal normal')
    return math.degrees(math.atan2(n[0], -n[1]))


class World:
    """Scene owner. Mask the vehicle NodePath out of both onboard cameras."""
    def __init__(self, parent, center, normal, diameter=.20, decoy=None):
        self.root = parent.attachNewNode('UAV field')
        self.root.setLightOff()
        self.center = tuple(center)
        self.normal = tuple(normal)
        self.diameter = float(diameter)
        _sky(self.root)
        self.ground = self.root.attachNewNode('ground')
        self.ground.setZ(GROUND_Z)
        _grass(self.ground)
        background = self.ground.attachNewNode('campus and stands')
        _campus(background)
        haze = Fog('atmospheric perspective')
        haze.setColor(.80, .88, .96)
        haze.setLinearRange(22., 161.)
        background.setFog(haze)
        self.gate_shadow = _gate_shadow(self.ground, center, normal)
        self.ring = self.root.attachNewNode('gate')
        self.ring.setPos(*center)
        self.ring.setH(_heading(normal))
        _hoop(self.ring, center[2]-GROUND_Z)
        self.paper = _paper(self.root, diameter)
        self.paper.setH(_heading(normal))
        self.set_target(center)
        if decoy is not None:
            self.decoy = _paper(self.root, .20)
            self.decoy.setPos(*decoy)
            h = _heading((-decoy[0], -decoy[1]))
            self.decoy.setH(h)
            support = _Mesh()
            length = decoy[2]-GROUND_Z
            support.box((0., .025, -length/2), (.026, .025, length), (69, 84, 89))
            support.box((0., .025, -length+.018), (.38, .33, .036), (72, 79, 78))
            sign = support.attach(self.root, 'decoy stand')
            sign.setPos(*decoy)
            sign.setH(h)
        self.vehicle = self.root.attachNewNode('quadcopter')
        _aircraft(self.vehicle)
        shadow = _Mesh()
        shade = (12, 35, 43)
        shadow.ellipse(0., 0., 0., .15, .105, shade)
        for i in (-1, 1):
            for j in (-1, 1):
                shadow.ellipse(.15*i, .15*j, 0., .13, .13, shade)
        self.shadow = shadow.attach(self.ground, 'aircraft shadow')
        self.shadow.setTransparency(TransparencyAttrib.M_alpha)
        self.set_vehicle((0., 0., .11), (0., 0., 0., 1.))

    def set_gate_visible(self, visible):
        """Use a standalone moving card for tracking without ring occlusion."""
        for obj in (self.ring, self.gate_shadow):
            if visible:
                obj.show()
            else:
                obj.hide()

    def set_target(self, xyz, hidden=False):
        self.paper.setPos(*xyz)
        if hidden:
            self.paper.hide()
        else:
            self.paper.show()

    def set_vehicle(self, xyz, quat_xyzw):
        x, y, z, w = quat_xyzw
        self.vehicle.setPos(*xyz)
        self.vehicle.setQuat(Quat(w, x, y, z))
        x, y, z = xyz
        self.shadow.setPos(x+SUN_X*(z-GROUND_Z), y+SUN_Y*(z-GROUND_Z), .013)
        self.shadow.setH(self.vehicle.getH())
        self.shadow.setAlphaScale(.48/(1.+.12*max(z, 0.)))


def _horizon(parent):
    mesh = _Mesh()
    rng = random.Random(45)
    for distance, ht, base in ((128., 21, (171, 196, 202)), (99., 12., (142, 174, 177))):
        prev = None
        count = 220
        first = None
        for i in range(count+1):
            a = i*TAU/count
            z = ht*(.72+.18*math.sin(a*5)+.10*math.cos(a*7.2)+.12*math.sin(a*13)+rng.random()*.06)
            x, y = distance*math.cos(a), distance*math.sin(a)
            step = ((x, y, -2.), (x, y, z))
            if i == 0:
                first = step
            if i == count:
                step = first
            if prev is not None:
                shadow = _tint(base, .87)
                mesh.poly((prev[0], step[0], step[1], prev[1]), (shadow, shadow, base, base))
            prev = step
    mesh.attach(parent, 'distant ridges')


def _building(parent, x, y, heading, floors, bays):
    """Strip windows, alternating reflective panes, louvers and continuous eaves."""
    shell, windows = _Mesh(), _Mesh()
    w, h = 3.45*bays, floors*3.3
    shell.box((0, 5.5, h/2), (w, 11., h), (207, 199, 175))
    shell.box((0, 5.5, h+.24), (w+.85, 11.9, .5), (210, 219, 213))
    shell.box((w*.24, 4., h+1.), (w*.21, 6., 1.7), (173, 182, 174))
    shell.box((-w*.25, 4., h+1.), (w*.22, 6., 1.7), (151, 158, 154))
    rng = random.Random(int(x+y))
    glass = [(70, 106, 131), (83, 120, 143), (84, 113, 131), (81, 121, 147), (62, 89, 108)]
    for k in range(floors):
        z = k*3.3
        shell.box((0, -.16, z+.59), (w, .34, 1.18), (219, 211, 193))
        shell.box((0, -.27, z+3.14), (w+.35, .67, .32), (175, 180, 174))
        for j in range(bays):
            xx = (j-bays/2)*3.45+.25
            for i in range(3):
                lo, hi = xx+i, xx+i+.93
                tone = rng.choice(glass)
                cap = _tint(tone, 1.23)
                windows.poly([(lo, -.05, z+1.18), (hi, -.05, z+1.18),
                              (hi, -.05, z+3.), (lo, -.05, z+3.)], [tone, tone, cap, cap])
        shell.box((0, -.19, z+2.6), (w, .12, .07), (166, 179, 184))
    for j in range(bays+1):
        color = (189, 146, 111) if j % 4 == 0 else (225, 219, 203)
        size = .54 if j % 4 == 0 else .28
        shell.box(((j-bays/2)*3.45, -.38, h/2), (size, .9, h+.4), color)
    wing = parent.attachNewNode('campus')
    wing.setPos(x, y, 0)
    wing.setH(heading)
    shell.attach(wing, 'lecture building')
    windows.attach(wing, 'tinted glazing')


def _trees(parent):
    rng = random.Random(1712)
    mesh, shades = _Mesh(), _Mesh()
    for i in range(115):
        a = (i+rng.uniform(-.35, .35))*TAU/115
        dist = (rng.uniform(43., 55.))/max(abs(math.sin(a)), abs(math.cos(a)))
        x, y = math.cos(a)*dist, math.sin(a)*dist
        radius = rng.uniform(1.3, 2.9)
        ht = radius*rng.uniform(1.75, 2.85)
        mesh.box((x, y, ht*.45), (.28, .28, ht*.9), (97, 91, 70))
        shades.ellipse(x+1., y+.8, .014, radius*1.3, radius, (69, 101, 61), 10)
        tone = rng.choice([(74, 122, 78), (98, 137, 70), (81, 131, 95), (68, 117, 91),
                           (104, 142, 79), (116, 152, 77), (78, 121, 75)])
        for j in range(3):
            u = x+(j-1)*.57*radius
            v = y+rng.uniform(-.45, .45)*radius
            z = ht-abs(j-1)*.56*radius
            r = radius*(.7 if j != 1 else .91)
            # Coherent colour shifts simulate sunlit crowns and cooler undersides.
            layers = []
            for elevation, spread in [(-1.1, .26), (-.55, .92), (.38, 1.), (1.07, .6), (1.32, .12)]:
                layer = []
                for k in range(7):
                    theta = k*TAU/7 + elevation*.3
                    wobble = rng.uniform(.83, 1.16)*r*spread
                    layer.append((u+math.cos(theta)*wobble, v+math.sin(theta)*wobble,
                                  z+(elevation+rng.uniform(-.15, .15))*r))
                layers.append(layer)
            for l, (lo, hi) in enumerate(zip(layers, layers[1:])):
                for k, pt in enumerate(lo):
                    factor = (.67, .85, 1., 1.12)[l]-.13*math.cos(k*TAU/7-1.1)
                    mesh.poly((lo[k-1], pt, hi[k], hi[k-1]), _tint(tone, rng.uniform(.91, 1.07)*factor))
            mesh.poly(layers[-1], _tint(tone, 1.16))
            mesh.poly(layers[0], _tint(tone, .64))
    shades.attach(parent, 'tree shadows')
    mesh.attach(parent, 'plane trees')


def _sports(parent):
    mesh = _Mesh()
    rail = (65, 110, 107)
    for s in (-1, 1):
        for i in range(-11, 12):
            mesh.box((4*i, s*42., 1.28), (.088, .088, 2.56), rail)
            mesh.box((s*39., 4*i, 1.28), (.088, .088, 2.56), rail)
        for j in range(4):
            z = .25+j*.75
            mesh.box((0, s*42., z), (88, .035, .041), rail)
            mesh.box((s*39., 0, z), (.035, 88, .041), rail)
        for x in (-3.66, 3.66):
            mesh.box((x, s*31, 1.22), (.12, .12, 2.44), (240, 239, 220))
            mesh.box((x, s*32, .07), (.094, 2., .12), (222, 226, 205))
        mesh.box((0, s*31, 2.44), (7.44, .12, .12), (240, 239, 220))
        for t in (-1, 1):
            x, y = s*33., t*38.
            steel = (142, 160, 166)
            mesh.box((x, y, 7.6), (.20, .20, 15.2), steel)
            mesh.box((x, y, 15.5), (3.1, .31, 1.46), (94, 110, 120))
            for i in range(5):
                for j in range(2):
                    mesh.box((x+(i-2)*.59, y-t*.20, 15.2+.61*j), (.51, .2, .48), (230, 232, 222))
    mesh.attach(parent, 'athletics floodlights fence and goals')


def _campus(parent):
    _horizon(parent)
    _trees(parent)
    _sports(parent)
    for building in [(-22, 58, 0, 5, 15), (30, 61, 0, 4, 12), (59, 10, -90, 5, 18),
                     (-56, -13, 90, 4, 15), (15, -59, 180, 4, 20)]:
        _building(parent, *building)


def _gate_shadow(parent, center, normal):
    """Project the ring and posts onto the field under a constant sun direction."""
    x, y, z = center
    z -= GROUND_Z
    a = math.radians(_heading(normal))
    ux, uy = math.cos(a), math.sin(a)
    color = (16, 34, 40)
    mesh = _Mesh()

    def pt(u, h):
        return x+ux*u+SUN_X*h, y+uy*u+SUN_Y*h, .009

    def arc(k, r):
        angle = k*TAU/80
        return pt(r*math.cos(angle), z+r*math.sin(angle))

    for i in range(80):
        mesh.poly((arc(i, .6), arc(i+1, .6), arc(i+1, .806), arc(i, .806)), color)
    for side in (-.75, .75):
        mesh.poly((pt(side-.02, 0), pt(side+.02, 0), pt(side+.02, z), pt(side-.02, z)), color)
    shadow = mesh.attach(parent, 'gate shadow')
    shadow.setTransparency(TransparencyAttrib.M_alpha)
    shadow.setAlphaScale(.40)
    return shadow
