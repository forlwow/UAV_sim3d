"""Loopback-only job queue for local dataset consumers."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import queue
import re
import threading
import traceback

from .unity_stereo import CAMERA, DEFAULTS, GRID, LIGHTS, RUNS, generate, identity, normalize, save, stage

SCHEMA = dict(create="POST /v1/sequences", status="GET /v1/sequences/{id}", defaults=DEFAULTS,
              grid=GRID, transmission_defaults=LIGHTS, camera=CAMERA, hz=10,
              bounds=dict(distance_m=[3,10], angle_deg=[-45,45], travel_m=[-.4,.4],
                          transmission=[0,1], frames=[1,100], spp=[1,384]),
              outputs="Local absolute paths. Use manifest for replay, truth for evaluation only.")


class Jobs:
    def __init__(self):
        self.pending = queue.Queue(maxsize=12)
        self.lock = threading.Lock()
        self.active = set()
        RUNS.mkdir(exist_ok=True, parents=True)
        threading.Thread(target=self.work, daemon=True).start()

    def get(self, key):
        path = RUNS / key / "status.json"
        if not path.exists():
            return None
        state = json.loads(path.read_text())
        if state["status"] in ("queued", "running") and key not in self.active:
            state.update(status="interrupted", error="re-submit the same request to retry")
        if state["status"] == "running":
            poses = stage(key) / "poses.jsonl"
            if poses.exists():
                state["pairs"] = poses.read_bytes().count(b"\n")
        return state

    def submit(self, body):
        p = normalize(body)
        key = identity(p)
        with self.lock:
            prior = self.get(key)
            if prior and (key in self.active or
                          prior["status"] == "done" and Path(prior["manifest"]).is_file()):
                return prior
            if self.pending.full():
                raise queue.Full()
            state = dict(id=key, status="queued", request=p, pairs=0, url="/v1/sequences/"+key)
            path = RUNS / key
            path.mkdir(exist_ok=True)
            self.active.add(key)
            save(path / "status.json", state)
            self.pending.put_nowait(state.copy())
            return state

    def work(self):
        while True:
            state = self.pending.get()
            key = state["id"]
            path = RUNS / key
            try:
                state.update(status="running")
                save(path / "status.json", state)
                if identity(state["request"]) != key:
                    raise RuntimeError("renderer changed while queued, please resubmit")
                result = generate(key, state["request"])
                state.update(status="done", **result)
            except Exception as exc:
                (path / "error.log").write_text(traceback.format_exc())
                state.update(status="failed", error=str(exc), logs=str(path))
            finally:
                with self.lock:
                    save(path / "status.json", state)
                    self.active.discard(key)
                self.pending.task_done()


class API(BaseHTTPRequestHandler):
    def send_json(self, status, obj):
        data = (json.dumps(obj, ensure_ascii=False) + "\n").encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path in ("/", "/v1/schema"):
            return self.send_json(200, SCHEMA)
        m = re.fullmatch(r"/v1/sequences/([0-9a-f]{24})", self.path)
        if m:
            status = self.server.jobs.get(m[1])
            if status:
                return self.send_json(200, status)
        self.send_json(404, {"error": "not found"})

    def do_POST(self):
        if self.path != "/v1/sequences":
            return self.send_json(404, {"error": "not found"})
        if self.headers.get_content_type() != "application/json" or self.headers.get("Origin"):
            return self.send_json(415, {"error": "use a local application/json client"})
        try:
            n = int(self.headers.get("Content-Length", "0"))
            if not 1 <= n <= 4096:
                raise ValueError("expected 1 to 4096 bytes")
            state = self.server.jobs.submit(json.loads(self.rfile.read(n)))
        except (ValueError, RecursionError) as exc:
            return self.send_json(400, {"error": str(exc)})
        except queue.Full:
            return self.send_json(429, {"error": "render queue full"})
        self.send_json(200 if state["status"] == "done" else 202, state)


def serve(port=8771):
    with ThreadingHTTPServer(("127.0.0.1", port), API) as server:
        server.jobs = Jobs()
        print(f"Unity stereo API http://127.0.0.1:{server.server_port}/v1/schema", flush=True)
        server.serve_forever()
