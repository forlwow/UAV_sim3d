// 长连接只保留最新的完整 JPEG，图像和点选元数据一起替换。
class SimVideo {
  constructor(view, compact=false) {
    this.compact = compact;
    this.controller = new AbortController();
    this.last = performance.now();
    this.timer = setInterval(() => {
      if (performance.now() - this.last > 2500) this.close();
    }, 250);
    this.read(view).catch(() => {}).finally(() => this.close());
  }
  close() {
    clearInterval(this.timer);
    this.controller.abort();
    this.ended = true;
    this.wake?.();
  }
  async read(view) {
    const r = await fetch('/video/' + view + (this.compact ? '?compact=1' : ''), {signal:this.controller.signal, cache:'no-store'});
    if (!r.ok) throw Error('HTTP ' + r.status);
    const reader = r.body.getReader();
    let bytes = new Uint8Array(0), offset = 0;
    async function take(n) {
      const result = new Uint8Array(n);
      for (let pos=0; pos<n;) {
        if (offset === bytes.length) {
          const chunk = await reader.read();
          if (chunk.done) throw Error('视频流结束');
          bytes = chunk.value;
          offset = 0;
        }
        const size = Math.min(n-pos, bytes.length-offset);
        result.set(bytes.subarray(offset, offset+size), pos);
        pos += size;
        offset += size;
      }
      return result;
    }
    let minDelta = Infinity, late = 0;
    while (!this.ended) {
      const h = new DataView((await take(24)).buffer);
      const size = h.getUint32(0), metaSize = h.getUint32(4);
      if (!size || size > 8*1024*1024 || metaSize > 1024*1024) throw Error('视频帧长度错误');
      const meta = new TextDecoder().decode(await take(metaSize));
      const jpeg = await take(size);
      this.last = performance.now();
      // 只比较经过的时间，不假定两台机器的时钟同步。持续积压就丢弃旧连接。
      const delta = this.last - h.getFloat64(8);
      minDelta = Math.min(minDelta, delta);
      const extra = delta - minDelta;
      late = extra > 320 ? late + 1 : 0;
      if (late >= 3) {
        this.compact = true;
        return;
      }
      this.frame = {jpeg, meta, age:h.getFloat64(16) + extra};
      this.wake?.();
    }
  }
  async next() {
    if (!this.frame && !this.ended) await new Promise(resolve => {this.wake=resolve});
    this.wake = null;
    const frame = this.frame;
    this.frame = null;
    if (!frame) throw Error('等待新画面');
    return frame;
  }
}

// 仅替换三维工作台内的本地相机请求，保留原监控页的识别叠加、点选及自选限帧。
let simCamera;
async function simCameraFetch(gen, url, options) {
  const live = () => CAM.on && gen === CAM.gen && !document.hidden && !window.frameElement?.hidden &&
    activeTab === 'mon' && !document.querySelector('#card-cam').classList.contains('collapsed') &&
    document.querySelector('#cam-fps').value === '0';
  if (!live() || !/^\/(fake\/)?snapshot\.jpg\?/.test(url)) return fetch(url, options);
  if (!simCamera || simCamera.gen !== gen || simCamera.ended) {
    simCamera?.close();
    const stream = simCamera = new SimVideo('snapshot', simCamera?.compact);
    stream.gen = gen;
    const guard = setInterval(() => {
      if (stream.ended || !live()) {clearInterval(guard); stream.close()}
    }, 150);
  }
  const stream = simCamera;
  const frame = await stream.next();
  // 停止仿真后只低频查看最后一帧，避免在已关闭的流上不断建连。
  if (stream.ended || frame.age>1000) await new Promise(resolve=>setTimeout(resolve,500));
  return new Response(frame.jpeg, {headers:{'Content-Type':'image/jpeg',
    'X-Frame-Age':String(frame.age/1000), 'X-Det':frame.meta}});
}
