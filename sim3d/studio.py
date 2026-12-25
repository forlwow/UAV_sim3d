"""复用上游监控页面。档案、脚本、子进程和终端全部隔离在本机。"""
from contextlib import ExitStack
from datetime import datetime
import errno
import hashlib
from http.cookies import SimpleCookie
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import shlex
import shutil
import signal
import subprocess
import sys
import threading
import time
from types import SimpleNamespace
from urllib.parse import urlsplit

from .interactive import DEFAULT, settings, atomic, command
from .network import StudioHTTP, allowed
from .terminal import status
from . import video
from .glass import GlassService, VIEWS

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
HOME = ROOT/'.studio'
RUNS = ROOT/'runs'


def read_json(path):
    return json.loads(path.read_text())


def digest(repo):
    h = hashlib.sha256()
    for path in (repo/'stage14_mission.py',repo/'gate_plan.py',repo/'flight_profile.py',repo/'vision_bridge.py', repo/'sim/run_sim.py', repo/'gcs_gate.py',
                 repo/'sim/dot20.py', repo/'stereo_calib.yaml', repo/'config/ground_clearance.yaml', *sorted((repo/'vb09').rglob('*.py')),
                 *sorted(HERE.glob('*.py'))):
        h.update(path.read_bytes())
    return h.hexdigest()


def tail(path, limit):
    if not path.is_file():
        return ''
    with path.open('rb') as f:
        f.seek(max(0, path.stat().st_size - limit))
        return f.read().decode(errors='replace')


class Studio:
    def __init__(self, repo, port, backend, fm):
        self.repo, self.port, self.backend, self.fm = repo, port, backend, fm
        self.lock = threading.RLock()
        self.glass = GlassService(repo, backend)
        self.token = secrets.token_urlsafe(20)
        self.process = self.output = self.plan = None
        self.info = {}
        self.script = HOME/'fly-sim.sh'
        self.sites = HOME/'sites'
        self.sites.mkdir(parents=True, exist_ok=True)
        RUNS.mkdir(exist_ok=True)
        seed = self.sites/'三维停靠.conf'
        if not seed.exists():
            seed.write_text('task=穿环\nscene=室内\ntakeoff_h=1.5\nz_low=0.8\nz_high=2.2\nxy_radius=16\n'
                            'target=红点\nmode=停靠\ndock_hold=6\npatrol_enabled=true\npatrol_plan=' +
                            json.dumps(dict(version=1, heading_reference='takeoff_heading', speed_mps=.5,
                                turn_rate_deg_s=25, scan_step_deg=45, dwell_s=1.5,
                                waypoints=[dict(id='P1', x_m=1.2, y_m=0., z_m=1.5)]))+'\n')
        script = str(repo/'stage14_mission.py')
        self.args = SimpleNamespace(fake=True, sites_dir=str(self.sites), launcher=str(self.script),
            task='gate', script=script, scripts={'gate':script}, log_root=str(HOME/'empty'), task_src='本机仿真')
        self.scene = settings(read_json(HOME/'scene.json')) if (HOME/'scene.json').exists() else DEFAULT.copy()
        self.store = fm.STORE
        self.store.mode = 'fake'
        self.store.config_fallback = fm.default_config(self.args)
        # 重新打开工作台后仍能查看上一场回放。脚本必须由当前工作台生成。
        previous = sorted(RUNS.glob('????????-??????-??????-interactive/index.html'))
        self.previous = previous[-1].parent.name if previous else None

    def running(self):
        return self.process is not None and self.process.poll() is None

    def configure(self, route, body):
        from vb09.monitor import launcher as ln
        from vb09.profile import patrol
        if self.running():
            raise ValueError('会话进行中，请先结束仿真')
        if route == '/sim/scene':
            scene = settings(body)
            atomic(HOME/'scene.json', json.dumps(scene).encode())
            self.scene = scene
            return dict(ok=True, scene=scene)
        temp = route == '/api/launcher_temp' or (route == '/api/launcher' and bool(body.get('temp')))
        name = '临时配置' if temp else str(body.get('name','')).strip()
        if not ln.NAME_RE.fullmatch(name) or name.startswith('__'):
            raise ValueError('档案名不合法')
        path = HOME/'temp.conf' if temp else self.sites/(name+'.conf')
        if route == '/api/launcher':
            knobs, sets, errors = ln.fp.parse_conf_text(path.read_text(), str(path))
            if errors:
                raise ValueError('、'.join(errors))
        else:
            knobs, sets = ln.normalize_config(body)
        generate = route != '/api/save' or bool(body.get('launcher'))
        result = ln.dry_run(self.args, knobs, sets, for_launcher=generate)
        if not result.get('ok'):
            raise ValueError('校验失败，'+'、'.join(result.get('errors',[])))
        mode = result['derived']['mode']
        if generate and mode['target'] != 'reddot':
            raise ValueError('此仿真只支持红点，请在起飞配置中选择红点')
        if route == '/api/save' and path.exists() and not body.get('overwrite'):
            return dict(ok=False, exists=True, error='同名档案已存在，请勾选覆盖或换名')
        profile = ln.fp.format_conf(knobs, header='仅限本机仿真', sets=sets)
        if route != '/api/launcher':
            if path.exists() and not temp:
                atomic(path.with_suffix('.conf.bak'), path.read_bytes())
            atomic(path, profile.encode())
        res = dict(ok=True, path=str(path), patrol_enabled=patrol.enabled(knobs),
                   dry_run_command='网页静态校验已通过', command='请生成仿真脚本')
        if not generate:
            return res
        ticket = secrets.token_hex(16)
        self.plan = dict(profile=profile, knobs=knobs, scene=self.scene.copy(), site=name, temp=temp,
                         config_digest=ln.config_digest(knobs,sets), patrol_live=patrol.enabled(knobs),
                         geometry=[result['params'][k] for k in ('D_BACK','L_F','L_R')],
                         mode=mode['key'], source=digest(self.repo), ticket=ticket,
                         gen_ts=time.time(), path=str(path), sha=hashlib.sha256(path.read_bytes()).hexdigest())
        text = ('#!/bin/sh\nset -eu\ncd '+shlex.quote(str(ROOT))+
                '\nunset PYTHONPATH\nexec .venv/bin/python -B -m sim3d.console '+str(self.port)+' '+ticket+'\n')
        atomic(self.script,text.encode())
        self.script.chmod(0o700)
        res['launcher'] = self.status()
        return res

    def status(self):
        result = dict(exists=bool(self.plan), command=str(self.script), now=time.time(), max_age=86400)
        if self.plan:
            p = self.plan
            path = Path(p['path'])
            result.update({k:p[k] for k in ('site','temp','gen_ts','patrol_live','config_digest','mode','ticket','scene')})
            result.update(conf_missing=not path.is_file(), script_missing=not self.script.is_file(),
                          conf_changed=not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest()!=p['sha'],
                          script_changed=p['scene']!=self.scene or digest(self.repo)!=p['source'])
        return result

    def start(self, body):
        status = self.status()
        if self.running() or not self.plan or body.get('ticket') != self.plan['ticket']:
            raise ValueError('已有运行中的会话，或脚本已更新，请重新核对')
        if any(status[k] for k in ('conf_changed','script_missing','script_changed')) or status['now']-status['gen_ts']>86400:
            raise ValueError('场景、档案或程序已变化，或脚本过期，请重新生成')
        if ('offline_session' not in (self.repo/'sim/run_sim.py').read_text() or
                not re.search(r'^def main\([^)]*\boffline\b', (self.repo/'gcs_gate.py').read_text(), re.M)):
            raise ValueError('当前 UAV_vision 缺少交互式离线接口。请指定兼容的工作区，参见 docs/DEPLOY.md。')
        out = RUNS/datetime.now().strftime('%Y%m%d-%H%M%S-%f-interactive')
        out.mkdir(mode=0o700)
        plan = {k:v for k,v in self.plan.items() if k not in ('ticket','path')}
        atomic(out/'plan.json',json.dumps(plan,ensure_ascii=False,indent=2).encode())
        os.mkfifo(out/'control',0o600)
        self.info = {}
        self.output = out
        self.args.log_root = str(out/'uav_logs')
        with (out/'worker.log').open('x') as log:
            self.process = subprocess.Popen([sys.executable,'-B','-u','-m','sim3d.worker',str(self.repo),
                str(out),self.backend],cwd=ROOT,stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT,
                start_new_session=True)
        threading.Thread(target=self.watch,args=(self.process,out),daemon=True).start()
        return dict(ok=True, run=out.name)

    def watch(self, process, out):
        last, configured = None, False
        offsets = {'telemetry.jsonl':0, 'detections.jsonl':0}
        while process.poll() is None:
            time.sleep(.06)
            if self.process is not process:
                return
            if not configured and (out/'config.json').exists():
                self.store.set_config(read_json(out/'config.json'))
                configured = True
            # 按行送入原网页的增量缓存，保留短暂阶段和每个回传帧。
            for name, offset in offsets.items():
                path = out/name
                if not path.is_file():
                    continue
                with path.open('rb') as f:
                    f.seek(offset)
                    for line in f:
                        if not line.endswith(b'\n'):
                            break
                        row = json.loads(line)
                        if name == 'telemetry.jsonl':
                            self.store.set_telemetry(row)
                        else:
                            self.store.set_gate(dict(row['state'],sim=True))
                        offsets[name] += len(line)
            if not (out/'live.json').exists():
                continue
            data = read_json(out/'live.json')
            if data['tel']['t'] == last:
                continue
            last = data['tel']['t']
            self.info = data
            self.store.set_state(**data['fc'])
            self.store.set_pose(*data['p'],*data['q'])
            self.store.set_vel(*data['v'])
            self.store.set_landed(1 if data['p'][2]<.05 else 2)
            if data.get('battery'):
                self.store.set_batt(data['battery'])
            self.store.set_cam(dict(cfg=dict(mode='gate_gcs'),sim=True))
        (out/'control').unlink(missing_ok=True)
        with self.lock:
            if self.process is process:
                self.previous = out.name if (out/'index.html').exists() else self.previous
                self.store.set_state(False,False,'SIM END')
                self.store.add_event('INFO',f'三维仿真结束，退出码 {process.returncode}','monitor')

    def stop(self):
        if self.running():
            try:
                # 保持渲染进程可用，先让任务子进程结束双目请求并归档。
                (self.output/'stop.request').touch()
                self.process.wait(7)
            except ProcessLookupError:
                pass
            except subprocess.TimeoutExpired:
                os.killpg(self.process.pid, signal.SIGKILL)
                self.process.wait()
            self.store.set_state(False,False,'SIM STOP')

    def send(self, event):
        if not self.running():
            raise ValueError('尚无正在运行的仿真')
        fd = os.open(self.output/'control', os.O_NONBLOCK|os.O_WRONLY)
        try:
            os.write(fd,json.dumps(event,allow_nan=False).encode()+b'\n')
        finally:
            os.close(fd)
        return dict(ok=True)

    def post(self, route, body):
        if not isinstance(body, dict):
            raise ValueError('请求必须是对象')
        with self.lock:
            if route in ('/sim/scene','/api/save','/api/launcher','/api/launcher_temp'):
                return self.configure(route, body)
            if route == '/sim/start':
                return self.start(body)
            if not self.output or body.get('run') != self.output.name:
                raise ValueError('会话已更换')
            if route == '/sim/input':
                key = command(body.get('key'))
                event = dict(key=key)
                if 'segment' in body and key not in ('m','j','l','x') and key not in 'wasdrfqe ':
                    event['segment'] = body['segment']
                return self.send(event)
            if route == '/sim/stop':
                self.stop()
                return dict(ok=True)
            raise ValueError('未知请求')

    def state(self):
        out = self.output
        running = self.running()
        info = self.info
        tel = info.get('tel',{})
        gate = tel.get('gate') or {}
        log = ''
        if out:
            log = tail(out/'mission.log',5400) or tail(out/'worker.log',2400)
            if not running and self.process.returncode:
                log += tail(out/'worker.log',1400)
        code = self.process.poll() if self.process else None
        title, hint = status(info, running, code)
        return dict(ok=True, running=running, run=out.name if out else None,
                    title=title, hint=hint, yaw=info.get('yaw'), last_key=info.get('key'),
                    reply=info.get('reply',''), events=info.get('events',[]), progress=info.get('progress',''),
                    mode=gate.get('mode') or tel.get('mode'), slow=bool((gate.get('plan') or {}).get('need_confirm')),
                    code=code, log=log,
                    scene=self.scene, phase=tel.get('phase'), segment=gate.get('seg'),
                    step=(gate.get('track') or {}).get('step'), patrol=tel.get('patrol'),
                    pos=info.get('p'), lag=info.get('lag'), dropped=info.get('dropped'),
                    ready=bool(out and (out/'hud.jpg').exists()),
                    replay=out.name if out and (out/'index.html').exists() else self.previous)


def handler(studio, trusted_peer=None):
    fm = studio.fm

    class Handler(fm.Handler):
        args = studio.args

        def end_headers(self):
            self.send_header('X-Frame-Options','SAMEORIGIN')
            self.send_header('Cross-Origin-Resource-Policy','same-origin')
            self.send_header('X-Content-Type-Options','nosniff')
            super().end_headers()

        def local(self):
            return ipaddress.ip_address(self.client_address[0]).is_loopback

        def authorized(self):
            cookie = SimpleCookie(self.headers.get('Cookie','')).get('sim_access')
            return self.local() or self.client_address[0] == trusted_peer or bool(cookie and secrets.compare_digest(cookie.value.encode(),studio.token.encode()))

        def check_host(self):
            host = self.headers.get('Host','')
            try:
                name = urlsplit('//'+host).hostname
                return name == 'localhost' or (name and allowed(name))
            except ValueError:
                return False

        def do_GET(self):
            try:
                self.get()
            except (BrokenPipeError,ConnectionResetError):
                return
            except (OSError,ValueError) as exc:
                self._send(404,dict(ok=False,error=str(exc)))

        def get(self):
            path = urlsplit(self.path).path
            if not self.check_host():
                return self.send_error(403)
            if path == '/':
                return self._send(200,(HERE/'studio.html').read_bytes(),'text/html; charset=utf-8')
            if path == '/video.js':
                return self._send(200,(HERE/'video.js').read_bytes(),'text/javascript; charset=utf-8')
            if path == '/sim/state':
                state = studio.state()
                state['control'] = self.authorized()
                if self.local():
                    state['token'] = studio.token
                if not state['control']:
                    state.update(log='',events=[],progress='',reply='',last_key=None)
                return self._send(200,state)
            out = studio.output
            if path.startswith('/video/'):
                view = path[7:]
                if not out or view not in video.FILES:
                    return self.send_error(404)
                return video.stream(self, studio, out, view, urlsplit(self.path).query == 'compact=1')
            if path in ('/hud.jpg','/outside.jpg','/snapshot.jpg','/fake/snapshot.jpg'):
                if not out:
                    return self.send_error(404)
                file = out/('snapshot.bin' if path.endswith('snapshot.jpg') else path[1:])
                frame = video.latest(file)
                if not frame:
                    return self.send_error(503)
                stamp,meta,content = frame
                headers = {'X-Frame-Age':str(max(0,(time.time_ns()-stamp)/1e9))}
                if meta:
                    headers['X-Det'] = meta.decode('ascii')
                return self._send(200,content,'image/jpeg',headers)
            if not self.authorized():
                return self._send(403,dict(ok=False,error='此设备仅可观察，请输入本机访问码'))
            if re.fullmatch(r'/watch/\d{8}-\d{6}-\d{6}-interactive/(index\.html|media/\d+-(view|left|right)\.jpg)',path):
                file = RUNS/path.removeprefix('/watch/')
                if file.resolve() != file:
                    return self.send_error(403)
                return self._send(200,file.read_bytes(),'image/jpeg' if path.endswith('.jpg') else 'text/html; charset=utf-8')
            if path in ('/glass','/glass/daylight.zip'):
                samples = RUNS/'glass-daylight.zip'
                ready = samples.is_file() and samples.resolve() == samples
                if path.endswith('.zip'):
                    if not ready:
                        return self.send_error(404)
                    with samples.open('rb') as source:
                        self.send_response(200)
                        self.send_header('Content-Type','application/zip')
                        self.send_header('Content-Disposition','attachment; filename="glass-daylight.zip"')
                        self.send_header('Content-Length',str(os.fstat(source.fileno()).st_size))
                        self.end_headers()
                        shutil.copyfileobj(source,self.wfile)
                    return
                html = (HERE/'glass.html').read_text().replace('__VIEWS__',json.dumps(VIEWS))
                html = html.replace('__SAMPLES__','' if ready else 'hidden')
                return self._send(200,html.encode(),'text/html; charset=utf-8')
            if path == '/monitor':
                html = (Path(fm.WEB_DIR)/'monitor.html').read_text()
                html = html.replace('VB09 飞行监控','VB09 · 三维仿真').replace('~/fly.sh','fly-sim.sh')
                html = html.replace('在普通 SSH 终端里直接运行即可起飞','仅启动本机仿真')
                html = html.replace('</head>', '<style>[data-tab="help"],[data-tab="chk"]{display:none!important}</style></head>')
                html = html.replace('<script src="views/cam.js">','<script src="/video.js"></script><script src="views/cam.js">')
                html = html.replace('<option value="200" selected>≤5 张/秒',
                                    '<option value="0" selected>跟随相机</option><option value="200">≤5 张/秒')
                html = html.replace('</body>', '''<script>
                window.simForm=digest=>!!SCHEMA&&(!LAST_PV?.ok||LAST_PV.config_digest!==digest||
                  JSON.stringify(formState().knobs)!==JSON.stringify(loadFormState()?.knobs));
                if(location.hash==='#cfg')document.querySelector('[data-tab=cfg]').click();
                document.getElementById('cam-url').value='/snapshot.jpg';
                </script></body>''')
                return self._send(200,html.encode(),'text/html; charset=utf-8')
            if path == '/views/cam.js':
                js = (Path(fm.WEB_DIR)/'views/cam.js').read_text()
                js = js.replace('const r = await fetch(u +', 'const r = await simCameraFetch(gen, u +')
                js = js.replace('document.hidden || activeTab', 'document.hidden || window.frameElement?.hidden || activeTab')
                js = js.replace('store("fm_cam_fps"', 'store("sim3d_cam_fps"')
                return self._send(200,js.encode(),'text/javascript; charset=utf-8')
            if path == '/views/monitor.js':
                js = (Path(fm.WEB_DIR)/'views/monitor.js').read_text()
                js = js.replace('SIM (不驱动)','SIM (仅虚拟飞机)').replace('REAL (会驱动)','离线仿真')
                return self._send(200,js.encode(),'text/javascript; charset=utf-8')
            if path == '/views/config.js':
                js = (Path(fm.WEB_DIR)/'views/config.js').read_text()
                js = js.replace('起飞：笔记本新开普通 SSH 窗口（tmux / VSCode 终端会被拒绝），登录飞机后直接运行',
                                '仅限本机仿真。在工作台启动，或在本机终端运行')
                js = js.replace('2. 起飞 —— 必须在笔记本新开的普通 SSH 窗口里（tmux / VSCode 终端会被拒绝）','2. 三维仿真')
                js = js.replace('  await refreshSites();','''  await refreshSites();
  if (!st) { $("#cfg-base").value="三维停靠"; await loadSite(); }''',1)
                return self._send(200,js.encode(),'text/javascript; charset=utf-8')
            if path == '/api/launcher':
                with studio.lock:
                    return self._send(200,studio.status())
            if path == '/api/sites':
                return self._send(200,dict(dir=str(studio.sites),sites=[
                    dict(name=p.stem,mtime=p.stat().st_mtime) for p in sorted(studio.sites.glob('*.conf'))]))
            if path.lstrip('/') in fm.WEB_FILES or path in ('/api/state','/api/config','/api/events','/api/stream',
                    '/api/logs','/api/log','/api/schema','/api/site'):
                return super().do_GET()
            return self.send_error(404)

        def do_POST(self):
            try:
                route = urlsplit(self.path).path
                origin = self.headers.get('Origin')
                if (not self.check_host() or (origin and origin != 'http://'+self.headers['Host'])
                        or self.headers.get_content_type() != 'application/json'
                        or not 0 < int(self.headers.get('Content-Length',0)) <= 65536):
                    return self.send_error(403)
                if route == '/sim/login':
                    if secrets.compare_digest(str(self._body().get('token','')).encode(), studio.token.encode()):
                        return self._send(200,dict(ok=True),extra={'Set-Cookie':
                            'sim_access='+studio.token+'; Path=/; HttpOnly; SameSite=Strict'})
                    return self._send(403,dict(ok=False,error='访问码错误'))
                if not self.authorized():
                    return self._send(403,dict(ok=False,error='需要本机访问码'))
                if route in ('/glass/render','/glass/clip'):
                    clip = route == '/glass/clip'
                    try:
                        data = studio.glass.get(self._body(),clip)
                    except (RuntimeError,TimeoutError) as exc:
                        return self._send(503,dict(ok=False,error=str(exc) or '离线渲染超时，请重试'))
                    if clip:
                        return self._send(200,data,'application/zip',
                                          {'Content-Disposition':'attachment; filename="glass-stereo.zip"'})
                    return self._send(200,data)
                if route in ('/api/preview','/api/select'):
                    return super().do_POST()
                res = studio.post(route,self._body())
                return self._send(200 if res['ok'] else 409,res)
            except (OSError,ValueError,KeyError,TypeError,AttributeError) as exc:
                return self._send(400,dict(ok=False,error=str(exc)))
    return Handler


def tailnet_handler(studio, peer):
    """仅用于独立回环端口，Tailscale Serve 负责添加 PROXY v1 来源。"""
    if ipaddress.ip_address(peer) not in ipaddress.ip_network('100.64.0.0/10'):
        raise ValueError('转发来源必须是 Tailscale IPv4 地址')

    class Forwarded(handler(studio, peer)):
        def local(self):
            return False

        def handle(self):
            if self.client_address[0] != '127.0.0.1':
                return
            line = self.rfile.readline(108)
            parts = line.split()
            if (not line.endswith(b'\r\n') or len(parts) != 6 or
                    parts[:3] != [b'PROXY', b'TCP4', peer.encode()]):
                return
            self.client_address = (peer, self.client_address[1])
            super().handle()

    return Forwarded


def serve_studio(repo, host, port, backend):
    if ROOT == repo or repo in ROOT.parents or ROOT in repo.parents:
        raise ValueError('工作台和上游项目需使用独立目录')
    HOME.mkdir(mode=0o700,exist_ok=True)
    os.environ['HOME'] = str(HOME)
    sys.path.insert(0,str(repo))
    import flight_monitor as fm
    from vb09.monitor import ros
    if Path(fm.__file__).resolve() != repo/'flight_monitor.py':
        raise RuntimeError('监控程序路径异常')
    studio = Studio(repo,port,backend,fm)

    def select(cmd):
        if not studio.running() or studio.plan['patrol_live']:
            return False, '当前会话不接受网页选点'
        studio.send(dict(select=cmd))
        return True, '已发送给仿真桥'
    ros.publish_select = select
    with ExitStack() as stack:
        peer = None
        peer_file = HOME/'tailscale-peer'
        if host == '0.0.0.0' and port == 8767 and peer_file.is_file():
            peer = peer_file.read_text().strip()
            proxy = stack.enter_context(StudioHTTP(('127.0.0.1',18767),tailnet_handler(studio,peer)))
            threading.Thread(target=proxy.serve_forever,daemon=True).start()
            stack.callback(proxy.shutdown)
            print(f'Tailscale Serve 入口 127.0.0.1:18767，仅接受 {peer}，免访问码', flush=True)
        try:
            server = stack.enter_context(StudioHTTP((host,port),handler(studio,peer)))
        except OSError as exc:
            if not peer or exc.errno != errno.EADDRINUSE:
                raise
            # WSL 镜像网络可能把 Windows Tailscale Serve 监听的 8767 视为已占用。
            # 保留原转发端口，本机脚本必须回连实际工作台端口。
            port = studio.port = 8768
            server = stack.enter_context(StudioHTTP(('127.0.0.1',port),handler(studio,peer)))
            host = '127.0.0.1'
            print('8767 已占用，本机改用回环 8768，Tailscale Serve 仍转发至 18767', flush=True)
        print(f'本机三维工作台 http://127.0.0.1:{port}/  监听 {host}  仅离线仿真',flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            studio.stop()
            studio.glass.close()
    return 0
