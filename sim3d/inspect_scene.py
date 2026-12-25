"""在本地浏览器中移动虚拟机位。无需启动仿真任务或 ROS。"""
import base64
from http.server import BaseHTTPRequestHandler
from .network import LocalHTTP
import json
import math
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import cv2
import numpy as np


def jpeg(image):
    ok, encoded = cv2.imencode('.jpg', image, [cv2.IMWRITE_JPEG_QUALITY, 89])
    if not ok:
        raise RuntimeError('JPEG 编码失败')
    return base64.b64encode(encoded).decode('ascii')


def inspect(renderer, port, host="127.0.0.1"):
    src = renderer.source
    page = Path(__file__).with_name('inspect.html').read_bytes()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def send_bytes(self, content, mime='application/json'):
            self.send_response(200)
            self.send_header('Content-Type', mime+'; charset=utf-8')
            self.send_header('Content-Length', str(len(content)))
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            try:
                self.wfile.write(content)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def do_GET(self):
            url = urlsplit(self.path)
            if url.path == '/':
                return self.send_bytes(page, 'text/html')
            if url.path != '/frame':
                return self.send_error(404)
            try:
                data = parse_qs(url.query)
                d, angle, z, yaw = [float(data[k][0]) for k in ('d','angle','z','yaw')]
                if not (.5 <= d <= 25 and abs(angle)<=180 and .15 <= z <= 9 and abs(yaw)<=180):
                    raise ValueError()
                view = data['view'][0]
                if view not in ('chase','field','overhead','side'):
                    raise ValueError()
            except (KeyError, ValueError, IndexError):
                return self.send_error(400)
            heading = math.degrees(math.atan2(-src.normal[1],-src.normal[0]))+angle
            a = math.radians(heading)
            pos = src.center - np.array([d*math.cos(a), d*math.sin(a), 0.])
            pos[2] = z
            sample = src.sample(pos, heading+yaw)
            sample['hidden'] = data.get('hide') == ['1']
            eyes, ext = renderer.render(sample, True, view)
            frame = src.detector.process(*eyes, 0.)
            hits = [dict(u=round(c.u,2), v=round(c.v,2), major=round(c.dmaj,1),
                         disp=round(c.disp,2) if np.isfinite(c.disp) else None) for c in frame.cands]
            self.send_bytes(json.dumps(dict(images=[jpeg(im) for im in (ext,*eyes)], hits=hits,
                                            diameter=round(renderer.world.diameter*100)),
                                       allow_nan=False).encode())

    # Panda3D 渲染和读回都在创建图形上下文的主线程执行。
    with LocalHTTP((host,port),Handler) as server:
        print(f'三维观察 http://{host}:{server.server_port}/  按 Ctrl+C 结束', flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
