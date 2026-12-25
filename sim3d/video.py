"""仿真直播。只取当前场次原子发布的最新帧，慢连接不向渲染器施加背压。"""
import os
import socket
import struct
import time

FILES = {'hud':'hud.jpg', 'snapshot':'snapshot.bin', 'outside':'outside.jpg'}


def latest(path, previous=None):
    try:
        if previous == path.stat().st_mtime_ns:
            return None
        with path.open('rb') as f:
            stamp = os.fstat(f.fileno()).st_mtime_ns
            raw = f.read()
    except FileNotFoundError:
        return None
    meta, jpeg = raw.split(b'\n', 1) if path.suffix == '.bin' else (b'', raw)
    return stamp, meta, jpeg


def packet(frame):
    stamp, meta, jpeg = frame
    # 大端 uint32 图像长度、元数据长度，float64 单调发送时间和发送时帧龄（毫秒）。
    return struct.pack('!IIdd', len(jpeg), len(meta), time.monotonic_ns()/1e6,
                       max(0, time.time_ns()-stamp)/1e6) + meta + jpeg


def compact_frame(frame):
    """缩小单个慢客户端的副本，保留原始检测坐标和宽高比。"""
    import cv2
    import numpy as np
    stamp, meta, jpeg = frame
    source = cv2.imdecode(np.frombuffer(jpeg, dtype=np.uint8), cv2.IMREAD_COLOR)
    small = cv2.resize(source, (704, 396), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode('.jpg', small, [cv2.IMWRITE_JPEG_QUALITY, 65])
    return (stamp, meta, buf.tobytes()) if ok else frame


def stream(handler, studio, out, view, compact=False):
    path = out/FILES[view]
    handler.close_connection = True
    handler.connection.settimeout(2)
    handler.connection.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 128*1024)
    handler.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    handler.send_response(200)
    handler.send_header('Content-Type','application/octet-stream')
    handler.send_header('Cache-Control','no-store, no-transform')
    handler.send_header('Connection','close')
    handler.end_headers()
    last = None
    deadline = time.monotonic()+5
    while studio.output == out and time.monotonic() < deadline:
        frame = latest(path, last)
        if frame:
            try:
                handler.wfile.write(packet(compact_frame(frame) if compact else frame))
            except OSError:
                break
            last = frame[0]
            deadline = time.monotonic()+5
        if not studio.running():
            break
        time.sleep(.005)
