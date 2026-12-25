"""Package two already rendered, matching camera views for offline inspection."""
import base64
import json
from pathlib import Path
import subprocess
import sys


def encode(path):
    data = subprocess.check_output(["ffmpeg", "-v", "error", "-i", str(path),
        "-frames:v", "1", "-c:v", "libwebp", "-quality", "96", "-f", "image2pipe", "-"])
    return "data:image/webp;base64," + base64.b64encode(data).decode()


before, after = map(Path, sys.argv[1:])
if json.loads((before / "corner.json").read_text()) != json.loads((after / "corner.json").read_text()):
    raise ValueError("mismatched shots")
template = """<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>转角玻璃 · 同机位反射对照</title>
<style>
body{margin:0;background:#12191c;color:#edf1ef;font:15px system-ui,sans-serif}main{margin:auto;padding:2%;max-width:1600px}
header,footer{display:flex;gap:10px;align-items:center;flex-wrap:wrap;justify-content:space-between}
h1{font-size:20px}small{color:#adc0bf}figure{position:relative;margin:10px 0;cursor:ew-resize;touch-action:none;overflow:hidden;aspect-ratio:16/9}
img{width:100%;display:block;user-select:none;pointer-events:none}#old,#line{position:absolute;inset:0}
#old{clip-path:inset(0 68% 0 0)}#line{left:32%;width:2px;background:white;box-shadow:0 0 4px #122}
input{flex:1;accent-color:#98ddcb}button{background:#213236;padding:6px 10px;border:1px solid #52726d;color:white;border-radius:6px;cursor:pointer}
.zoom img{width:215%;transform:translate(-9%,-14%)}.zoom #old{width:100%;overflow:hidden}
</style><main><header><h1>转角窗 · 同机位反射对照</h1><small>3840 × 2160　/　384 次采样　/　拖动分界线</small>
<button>局部放大</button></header>
<figure><img alt="新反射" src="NEW_IMAGE"><div id="old"><img alt="原反射" src="OLD_IMAGE"></div><div id="line"></div></figure>
<footer>原版 · 256<input aria-label="反射分界" type="range" min="0" max="1000" value="320">新版 · 2048</footer>
<p><small>数值为 HDRP 天空反射立方贴图每面的边长。玻璃平滑度同时从 0.991 调至 1。两图均为降噪后 WebP 预览。</small></p>
</main><script>
const q=s=>document.querySelector(s), f=q('figure'), slider=q('input');
slider.oninput=()=>{const x=slider.value/10;q('#line').style.left=x+'%';q('#old').style.clipPath='inset(0 '+(100-x)+'% 0 0)'};
function drag(e){const r=f.getBoundingClientRect();slider.value=1000*(e.clientX-r.left)/r.width;slider.oninput()}
f.onpointerdown=e=>{f.setPointerCapture(e.pointerId);drag(e)};f.onpointermove=e=>{if(f.hasPointerCapture(e.pointerId))drag(e)};
q('button').onclick=()=>{q('button').textContent=f.classList.toggle('zoom')?'查看全图':'局部放大'};
</script></html>"""
(after / "compare.html").write_text(template.replace("NEW_IMAGE", encode(after / "corner.png"))
                                   .replace("OLD_IMAGE", encode(before / "corner.png")))
