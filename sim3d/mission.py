"""仅供独立子进程。复用 UAV_vision 的 ROS 桩、位置环、任务和原场景断言。"""
import argparse
import importlib
import json
import math
import os
from pathlib import Path
from queue import Empty, Full, Queue
import runpy
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback

import numpy as np

from .source import SCENARIOS

DELAY = .2


def load_fixture(repo):
    """先确认所有 ROS 模块都来自指定仓库内的桩，再导入桥和仿真。"""
    if not __debug__:
        raise RuntimeError("请关闭 Python -O，否则原场景验收断言会失效")
    sim = repo / "sim"
    stubs = sim / "stubs"
    sys.dont_write_bytecode = True
    sys.path[:0] = [str(stubs), str(repo), str(sim)]
    for name in ("rospy", "mavros_msgs.msg", "mavros_msgs.srv", "geometry_msgs.msg",
                 "nav_msgs.msg", "sensor_msgs.msg", "std_msgs.msg", "dot20"):
        expected = (sim if name == "dot20" else stubs) / (name.replace(".", "/") + ".py")
        if not expected.is_file() or expected.resolve() != expected:
            raise RuntimeError("仿真模块缺失或路径异常 " + str(expected))
        mod = importlib.import_module(name)
        if Path(mod.__file__).resolve() != expected:
            raise RuntimeError(f"{name} 并非本项目指定的本地仿真模块，退出")
    return sys.modules["dot20"]


def _json(value):
    def convert(obj):
        if isinstance(obj, np.ndarray):
            return obj.tolist()
        if isinstance(obj, np.generic):
            return obj.item()
        raise TypeError(type(obj))
    return json.dumps(value, ensure_ascii=False, default=convert, allow_nan=False)


def _timing(ms):
    if not ms:
        return {}
    return {key: round(float(value), 2) for key, value in
            zip(("p50", "p95", "max"), np.percentile(ms, [50, 95, 100]))}


def _scene_class(src, client, report, telemetry, detections, dash=False, session=None):
    class RenderedScene(src.Scene):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.incoming = Queue(maxsize=1)
            self.arrivals = Queue(maxsize=64 if session else 8)
            self.delays = []
            self.render_times = []
            self.captures = 0
            self.dropped = 0
            self.verified = False
            self.t0 = self.last_stamp = None
            self.vehicle = None
            self.paper_torn = None
            self.failure = None
            self.segments = []
            self.steps = []
            report["scene"] = self

        def capture(self, now, p, q):
            # 原 Scene 负责目标路线、遮挡计划、外参和用于验收的轨迹。
            # queue 此时只有本模拟线程读写，外部渲染完全不阻塞位置环。
            super().capture(now, p, q)
            record = self.queue.get_nowait()
            if record is None:  # 父脚本退出时的哨兵
                return
            stamp, pose, disks = record
            if self.t0 is None:
                self.t0 = stamp
            if disks:
                target = np.mean(disks[-1], axis=0)
            elif self.trace:
                target = np.array(self.trace[-1]["target"])
            else:
                target = src.CENTER.copy()
            self.captures += 1
            # 仅使用上游模型已发生的撕纸结果。按采集时刻冻结可见性，
            # 让仍在传输的旧帧保持原像素，保留红点坐标供事后核验。
            if dash and self.paper_torn is None and self.vehicle and self.vehicle.paper == "torn":
                self.paper_torn = dict(index=self.captures, stamp=stamp,
                                       t=round(stamp - self.t0, 5), position=list(p))
            hidden = not disks or self.paper_torn is not None
            shot = (pose, np.array(p), np.array(q), target, hidden, stamp)
            try:
                self.incoming.put_nowait((self.captures, shot))
            except Full:
                try:
                    self.incoming.get_nowait()
                    self.dropped += 1
                except Empty:  # 消费者此刻正好取走
                    pass
                self.incoming.put_nowait((self.captures, shot))

        def _fault(self):
            self.failure = traceback.format_exc()
            print(self.failure, file=sys.stderr, flush=True)
            src.rospy.signal_shutdown("3D 仿真异常")

        def next_pair(self, timeout):
            index, shot = self.incoming.get(timeout=timeout)
            begin = time.perf_counter()
            eyes = client.capture(*shot)
            ms = (time.perf_counter() - begin) * 1000.
            if any(img.dtype != np.uint8 or img.shape != (*self.rig.size[::-1], 3) for img in eyes):
                raise ValueError("渲染必须返回两张与标定一致的 BGR uint8 图像")
            return index, shot, ms, eyes

        def process(self):
            worker = threading.Thread(target=self._publish, name="vision-delay", daemon=True)
            worker.start()
            try:
                if session:
                    session.ground(self)
                    return
                while not src.rospy.is_shutdown():
                    try:
                        index, shot, render_ms, eyes = self.next_pair(.05)
                    except Empty:
                        continue
                    packet = src.frame_to_msg(self.det.process(*eyes, shot[-1]))
                    self.arrivals.put((index, shot, packet, render_ms), timeout=.75)
            except Exception:
                self._fault()
            finally:
                worker.join(timeout=1.)
                if worker.is_alive():
                    self.failure = "融合线程未能退出"

        def _publish(self):
            try:
                while not src.rospy.is_shutdown():
                    try:
                        index, shot, packet, render_ms = self.arrivals.get(timeout=.05)
                    except Empty:
                        continue
                    _, position, quat, target, hidden, stamp = shot
                    fr = src.frame_from_msg(packet)
                    due = stamp + (session.latency() if session else DELAY)
                    while not src.rospy.is_shutdown() and due > time.time():
                        time.sleep(min(.05, max(0., due - time.time())))
                    if src.rospy.is_shutdown():
                        return
                    # 定位器只读位姿缓冲区和检测结果，不传入渲染器的真值。
                    body, why = self.poses.at(stamp)
                    camera = body @ self.extrinsic if body is not None else None
                    self.inbox.apply(self.loc, self.poses, self.extrinsic)
                    self.loc.update(fr, camera, stamp)
                    extra = self.loc.extra(fr, camera)
                    delay = (time.time() - stamp) * 1000.
                    state = self.out.emit(fr, stamp, why, delay, extra=extra)
                    if state.get("published") and state["sel"]["state"] == "bound":
                        self.bound.append((state["trk_id"], state["target"], state.get("D_trk")))
                    if session:
                        session.state = state
                    self.last_stamp = stamp
                    self.delays.append(delay)
                    self.render_times.append(render_ms)
                    detections.write(_json(dict(
                        index=index, stamp=stamp, t=round(stamp - self.t0, 5),
                        position=position, quat_xyzw=quat, target=target, hidden=hidden,
                        paper_torn=self.paper_torn is not None and stamp >= self.paper_torn["stamp"],
                        pixels=packet["cands"], state=state, latency_ms=round(delay, 3),
                        render_ms=round(render_ms, 3))) + "\n")
            except Exception:
                self._fault()

        def operator(self, data, veh):
            try:
                self.vehicle = veh
                if session:
                    session.operator(self, data, veh)
                else:
                    super().operator(data, veh)
                gate = data.get("gate") or {}
                for values, value in ((self.segments, gate.get("seg")),
                                      (self.steps, (gate.get("track") or {}).get("step"))):
                    if value and (not values or value != values[-1]):
                        values.append(value)
                telemetry.write(_json(data) + "\n")
                client.telemetry(data)
            except Exception:
                self._fault()

        def verify(self, veh, telem, segs, dash):
            super().verify(veh, telem, segs, dash)
            self.verified = True

        def stats(self):
            result = dict(verified=self.verified, captures=self.captures, frames=len(self.delays),
                          dropped=self.dropped, stale_500ms=sum(ms > 500. for ms in self.delays),
                          latency_ms=_timing(self.delays), render_ms=_timing(self.render_times),
                          segments=self.segments, steps=self.steps, keys=self.sent, reviews=self.reviews,
                          bound_frames=len(self.bound), worker_error=self.failure, paper_torn=self.paper_torn)
            result["unfinished_at_shutdown"] = self.captures - len(self.delays) - self.dropped
            if self.last_stamp is not None and self.last_stamp > self.t0:
                result["delivered_hz"] = round((len(self.delays) - 1) / (self.last_stamp - self.t0), 2)
            if self.motion and not self.follow_loss:
                # 口径与 Scene.verify_follow 保持一致，含短暂遮挡和恢复。
                pairs = [(np.array(p), c) for t, p, c in self.motion if 1. <= t <= 11.5]
                if pairs:
                    errors = [np.linalg.norm(p - c - 3. * self.normal) for p, c in pairs]
                    ranges = [np.linalg.norm((p - c)[:2]) for p, c in pairs]
                    result["follow"] = dict(horizontal_min_m=min(ranges), horizontal_max_m=max(ranges),
                                            error_median_m=np.median(errors), error_max_m=max(errors),
                                            error_end_m=errors[-1])
            if self.front:
                pos, yaw = self.front[-1]
                delta = np.array(pos) - src.CENTER
                along = float(delta @ self.normal)
                off = float(np.linalg.norm(delta - along * self.normal))
                result["front"] = dict(position=pos, distance_m=along, offset_m=off,
                                       angle_deg=math.degrees(math.atan2(off, along)),
                                       yaw_error_deg=math.degrees(math.acos(np.clip(
                                           -src.direction(math.degrees(yaw)) @ self.normal, -1., 1.))))
            if self.vehicle:
                v = self.vehicle
                result["flight"] = dict(position=v.p, armed=v.armed, mode=v.mode, paper=v.paper,
                                        cross=v.cross, land_requests=v.land_requests, max_tilt_deg=v.max_tilt,
                                        min_margin_m=self.min_margin if math.isfinite(self.min_margin) else None)
            return result

    return RenderedScene


def run(repo, output, scenario, client_factory):
    """只在专用子进程调用。上游脚本会改写 sys.argv、stdin、HOME 和 time.time。"""
    repo, output = Path(repo).resolve(), Path(output).resolve()
    if repo == output or repo in output.parents:
        raise ValueError("运行目录必须位于 UAV_vision 之外")
    if scenario not in (*SCENARIOS, "interactive"):
        raise ValueError(scenario)
    src = load_fixture(repo)
    output.mkdir(parents=True, exist_ok=True)
    result = dict(scenario=scenario, passed=False, delay_ms=DELAY * 1000., repo=str(repo),
                  ros_stub=src.rospy.__file__, seed=3)
    for key, command in (("commit", ["rev-parse", "HEAD"]), ("changes", ["status", "--porcelain"])):
        result[key] = subprocess.run(["git", "-C", str(repo)] + command, capture_output=True,
                                     text=True).stdout.strip()
    for key in ("SIM_WEB_SEL", "SIM_DOT_YAW", "SIM_FOLLOW_TRACE"):
        os.environ.pop(key, None)
    script = repo / "sim/run_sim.py"
    sys.argv = [str(script), scenario]
    report = {}
    with tempfile.TemporaryDirectory(dir=output) as temp, \
            (output / "telemetry.jsonl").open("x", encoding="utf-8", buffering=1) as telemetry, \
            (output / "detections.jsonl").open("x", encoding="utf-8", buffering=1) as detections:
        tempfile.tempdir = temp  # 上游临时档案及 HOME 都放在本次输出目录，退出前归档
        client = client_factory(output)
        started = time.monotonic()
        try:
            session = None
            if scenario == "interactive":
                from .interactive import Interactive
                session = Interactive(src, output)
                result.update(delay_ms=session.s['delay'], scene_settings=session.s)
            src.Scene = _scene_class(src, client, report, telemetry, detections,
                                     dash=session is not None or scenario in ("patrol_dot20_dash", "patrol_dot20_side_dash"),
                                     session=session)
            ctx = runpy.run_path(str(script), run_name="__main__", init_globals={"offline_session": session})
            scene = report["scene"]
            if session and (output/'stop.request').exists() and not scene.failure:
                result.update(completed=False, phase="stopped", error="操作员终止仿真")
                print("操作员终止仿真，保留最后遥测，不计为完成降落。", flush=True)
                return 1
            if session and ctx.get("rc") == 1 and not scene.failure and session.tel.get("phase") == "preflight_failed":
                reason = "起飞前检查未通过"
                for path in Path(temp).glob("*/uav_logs/*/height_control.jsonl"):
                    with path.open(encoding="utf-8") as log:
                        first = json.loads(log.readline() or "{}")
                    if first.get("event") == "preflight_failed":
                        reason = first.get("reason") or reason
                result.update(completed=False, phase="preflight_failed", error=reason)
                print("仿真预检拒绝：", reason, "日志目录", output / "uav_logs", flush=True)
                return 1
            if not (session.finished if session else scene.verified) or scene.failure or ctx.get("rc") != 0 or not scene.delays:
                raise RuntimeError(scene.failure or ("交互会话未正常结束" if session else "未完成原场景验收"))
            if session:
                result.update(passed=None, completed=True)
            else:
                result["passed"] = True
        except BaseException:
            result["error"] = traceback.format_exc()
            raise
        finally:
            src.rospy.signal_shutdown("3D 仿真结束")
            if session:
                os.close(session.reader)
            result["duration_s"] = round(time.monotonic() - started, 3)
            if "scene" in report:
                result.update(report["scene"].stats())
            (output / "mission.json").write_text(_json(result) + "\n", encoding="utf-8")
            for name in ("uav_logs", "sim.conf"):
                for item in Path(temp).glob("*/" + name):
                    shutil.move(str(item), output / name)
            client.close()
            tempfile.tempdir = None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--scenario", choices=(*SCENARIOS, "interactive"), required=True)
    args = parser.parse_args()
    from .transport import Client
    return run(args.repo, args.output, args.scenario, Client)


if __name__ == "__main__":
    sys.exit(main())
