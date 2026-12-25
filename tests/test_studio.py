import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from sim3d.interactive import Interactive, DEFAULT, command, normal, settings
from sim3d.network import allowed
from sim3d.source import DEFAULT_REPO


class StudioTests(unittest.TestCase):
    def test_allowlist(self):
        for a in ['127.0.0.1','10.0.0.1','192.168.42.4','172.31.255.255','100.64.0.0','100.127.255.255']:
            self.assertTrue(allowed(a))
        for a in ['100.63.255.255','100.128.0.0','172.32.0.1','8.8.8.8','169.254.1.1','0.0.0.0']:
            self.assertFalse(allowed(a))

    def test_scene(self):
        for key, value in [('cm',10), ('x', float('nan')), ('tx',float('inf')), ('view','../'), ('spike',101)]:
            with self.assertRaises(ValueError):
                settings(dict(DEFAULT, **{key:value}))
        self.assertAlmostEqual(normal(dict(DEFAULT,face=90))[1],-1.)

    def test_terminal(self):
        for key in ['y 12\n','n\n','t','j','g','l',' ', 'c']:
            self.assertEqual(command(key),key)
        for key in ['ggg','y\ng','\x03','$(date)',None]:
            with self.assertRaises(ValueError):
                command(key)

    def test_link(self):
        import random
        sim = Interactive.__new__(Interactive)
        sim.rng = random.Random(3)
        sim.s = dict(DEFAULT,jitter=70)
        self.assertTrue(all(.13 <= sim.latency() <= .27 for _ in range(100)))
        sim.s['spike'] = 100
        self.assertEqual(sim.latency(),.8)

    def test_generation(self):
        # 模拟器和网页都有模块全局量。使用独立进程和临时 HOME。
        with tempfile.TemporaryDirectory() as root:
            subprocess.run([sys.executable,'-B','-c',GENERATION,
                            os.environ.get('UAV_VISION',str(DEFAULT_REPO))],
                           check=True,env=dict(os.environ,HOME=root),timeout=20)


GENERATION = """
import os, sys
from pathlib import Path
from sim3d import studio as st
repo = Path(sys.argv[1]).resolve()
sys.path.insert(0,str(repo))
import flight_monitor as fm
st.HOME = Path(os.environ['HOME'])/'private'
st.RUNS = st.HOME/'runs'
app = st.Studio(repo, 18767, 'cpu', fm)
knobs,sets,path,errors=fm.fp.load_site('三维停靠',str(app.sites))
assert not errors
body=dict(knobs=knobs,sets=sets,name='test',launcher=True)
res=app.post('/api/save',body)
assert res['ok'] and app.plan['patrol_live']
script=app.script.read_text()
assert 'sim3d.console' in script and 'stage14' not in script and 'roslaunch' not in script
assert not app.status()['script_changed']
from unittest.mock import patch
with patch.object(Path, 'read_text', return_value='def main(): pass'):
    try:
        app.post('/sim/start',dict(ticket=app.plan['ticket']))
    except ValueError as exc:
        assert '离线接口' in str(exc)
    else:
        raise AssertionError('不兼容的上游不应启动交互进程')
real_read = Path.read_bytes
def changed_yaml(path):
    data = real_read(path)
    return data + b'# test' if path == repo/'config/ground_clearance.yaml' else data
with patch.object(Path,'read_bytes',changed_yaml):
    assert app.status()['script_changed']
assert not app.status()['script_changed']
assert not app.post('/api/save',body)['ok']
app.post('/sim/scene',dict(st.DEFAULT,delay=400))
assert app.status()['script_changed']
try:
    app.post('/sim/start',dict(ticket=app.plan['ticket']))
except ValueError:
    pass
else:
    raise AssertionError('旧脚本未失效')
assert not app.running()
assert not (Path.home()/'fly.sh').exists()
"""

class AccessTests(unittest.TestCase):
    def test_controller_access(self):
        from types import SimpleNamespace
        from sim3d.studio import handler
        page = handler(SimpleNamespace(fm=SimpleNamespace(Handler=object),args=None,token='demo'))
        req = page()
        req.headers = dict(Host='192.168.42.4:8767')
        req.client_address = ('192.168.42.11', 30256)
        self.assertTrue(req.check_host())
        self.assertFalse(req.authorized())
        req.headers['X-Forwarded-For'] = '127.0.0.1'
        req.headers['Cookie'] = 'sim_access=wrong'
        self.assertFalse(req.authorized())
        req.headers['Cookie'] = 'sim_access=demo'
        self.assertTrue(req.authorized())
        req.headers['Host'] = 'untrusted.example'
        self.assertFalse(req.check_host())
        req.client_address = ('127.0.0.1', 30256)
        req.headers = dict(Host='localhost:8767')
        self.assertTrue(req.authorized() and req.check_host())

    def test_tailnet_proxy(self):
        from types import SimpleNamespace
        from io import BytesIO
        from sim3d.studio import tailnet_handler
        seen = []
        class Fake:
            def handle(self):
                seen.append((self.client_address[0], self.local(), self.authorized()))
        app = SimpleNamespace(fm=SimpleNamespace(Handler=Fake),args=None,token='demo')
        page = tailnet_handler(app,'100.98.76.2')
        with self.assertRaises(ValueError):
            tailnet_handler(app,'127.0.0.1')
        for source in ['127.0.0.1','100.98.76.2']:
            for peer in ['127.0.0.1','100.98.76.3','100.98.76.2']:
                req = page()
                req.headers = {'X-Forwarded-For':'127.0.0.1'}
                req.client_address = (source, 9999)
                req.rfile = BytesIO(f'PROXY TCP4 {peer} 100.98.76.1 4567 8767\r\n'.encode())
                req.handle()
        self.assertEqual(seen,[('100.98.76.2',False,True)])
        from sim3d.studio import handler
        req = handler(app, '100.98.76.2')()
        req.headers = {'X-Forwarded-For':'100.98.76.2'}
        req.client_address = ('100.98.76.3',5555)
        self.assertFalse(req.authorized())
        req.client_address = ('100.98.76.2',5555)
        self.assertTrue(req.authorized())
        self.assertFalse(req.local())
