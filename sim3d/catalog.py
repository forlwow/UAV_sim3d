"""离线浏览 runs/ 中的本地场景、录像和验收证据。"""
import json
from pathlib import Path
from html import escape
from urllib.parse import quote

from .replay import thumbnail

ROOT = Path(__file__).resolve().parents[1] / 'runs'
TITLES = {'preview':'场地与双目预览','dock':'斜视抵近与停靠','follow':'独立移动红点跟随',
          'side_dash':'斜视抵近与穿环','dash':'正面穿环','loss':'抵近中丢失目标',
          'follow_loss':'跟随中持续遮挡','stress':'固定环遮挡移动红点','interactive':'自定义交互仿真'}
LABELS = {'preview':'场景预览','pass':'通过','fail':'未通过','已结束':'已结束'}


def entry(directory):
    m = json.loads((directory/'meta.json').read_text())
    if m['result'] not in LABELS or not (directory/'index.html').is_file():
        return None
    frames = [json.loads(line) for line in (directory/'frames.jsonl').read_text().splitlines()]
    task = 'stress' if m.get('fixed_ring_stress') else m['scenario'].removeprefix('patrol_dot20_')
    img = next((row for row in frames if row['step']=='locked' or row['step']=='follow'),frames[0])
    if task in ('dash','side_dash'):
        img = next((row for row in frames if row['seg']=='dash' and row['hidden']),img)
    if task == 'stress':
        img = next((row for row in frames if row['step']=='follow' and not row['hidden']
                    and not row.get('uv') and row['t']>61),img)
    key = 'left' if task=='stress' else 'view'
    url = quote(directory.name)+'/'
    status = m['result']
    extra = ''.join(f'<a href="{url}{filename}">{label}</a>' for filename, label in
                    [('flight.mp4','视频'),('mission.json','数据')] if (directory/filename).is_file())
    title = escape(TITLES.get(task, task))
    cover = thumbnail(directory, img[key])
    row = f'''<article><a href="{url}index.html"><img src="data:image/jpeg;base64,{cover}" alt="{title}">
    <div><strong>{title}</strong><b class="{status}">{LABELS[status]}</b></div></a>
    <small>{escape(directory.name)} · {frames[-1]['t']:.1f} s</small>
    <nav><a href="{url}index.html">打开回放 ↗</a>{extra}</nav></article>'''
    return list(TITLES).index(task) if task in TITLES else 99, row


def build_catalog():
    ROOT.mkdir(exist_ok=True)
    items = [item for p in ROOT.glob('*/meta.json') if (item:=entry(p.parent))]
    content = ''.join(html for _,html in sorted(items))
    path = ROOT/'index.html'
    path.write_text('''<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>室外双目仿真 · 本地回放</title>
<style>
*{box-sizing:border-box}body{max-width:1440px;margin:auto;padding:3vw;color:#eaf2fa;background:#0d1116;font:15px/1.55 system-ui,sans-serif}
h1{font-size:clamp(22px,3vw,34px);margin:0}p,small{color:#acbcc9}p{margin:5px 0 22px}
main{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(350px,100%),1fr));gap:18px}
article{border-radius:12px;overflow:hidden;border:1px solid #2b3949;background:#151d27}article:hover{border-color:#68ddbd}
img{width:100%;display:block;aspect-ratio:16/9;object-fit:cover}a{color:inherit;text-decoration:none}div,nav{display:flex;align-items:center;margin:14px 16px;gap:15px}div{justify-content:space-between;margin-bottom:4px}
strong{font-size:17px}small{margin:0 16px}b{font-size:13px;color:#6debc5}.fail{color:#ff928a}.preview{color:#c0d1ee}
nav a{color:#aac2d5}nav a:first-child{color:#6debc5;margin-right:auto}a:hover{text-decoration:underline}
</style><h1>室外双目仿真</h1><p>本机记录 · 标准任务自动确认 · 交互任务由终端控制 · 简化局部定位 · 未连接实机</p>
<p>若预览器无法打开子页面，在 UAV_sim3d 目录运行 <code>./run replay</code>，从终端显示的本机地址进入。</p>
<main>'''+content+'</main></html>', encoding='utf-8')
    return path


if __name__ == '__main__':
    print(build_catalog())
