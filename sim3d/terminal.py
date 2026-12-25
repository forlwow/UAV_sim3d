"""三维终端适配。飞行流程、速度和许可仍由上游任务决定。"""
from collections import deque
import logging

MOTION = 'wasdrfqe '
AUTOMATIC = {'patrol_review', 'patrol_scan', 'patrol_transit', 'patrol_return',
             'align', 'wait', 'commit', 'hold', 'scan', 'repo'}


class Pilot:
    """将复核时的接管键译为 M。上游切段会清空键盘，收到手动遥测后补发新鲜的首键。"""
    def __init__(self):
        self.pending = None
        self.reply = ''
        self.last = ''

    def dispatch(self, phase, seg, keys, now):
        manual = phase == 'gate' and seg == 'manual'
        reviewing = phase == 'gate' and seg == 'patrol_review'
        if not reviewing:
            self.reply = ''
        if self.pending and (now > self.pending[1] or phase != 'gate' or
                             seg not in AUTOMATIC or keys):
            if manual and not keys and now <= self.pending[1]:
                keys = [self.pending[0]]
            self.pending = None
        for k in keys:
            self.last = {' ': '空格', '\n': '回车', '\x7f': '退格'}.get(k,k.strip().upper())
            if k in ('x','l','j','m'):
                self.pending = None
                self.reply = ''
                yield k
                continue
            if reviewing and k == ' ' and self.reply.startswith('y'):
                self.reply += ' '
                yield k
                continue
            if k in MOTION:
                self.reply = ''
                if not manual and phase == 'gate' and seg in AUTOMATIC:
                    self.pending = (k, now + .45)
                    yield 'm' if reviewing else k
                elif manual:
                    yield k
                continue
            if reviewing:
                if k.endswith('\n'):
                    self.reply = ''
                elif k == '\x7f':
                    self.reply = self.reply[:-1]
                else:
                    self.reply = (self.reply + k)[:17]
            elif k.endswith('\n') or k == '\x7f':
                # 待复核回复不得延迟落到手动 N 或冲刺 Y。
                continue
            yield k


class FlightOutput(logging.Handler):
    """进度覆盖显示。保留普通事件和警告，GCS 详细统计只写入原始日志。"""
    def __init__(self):
        super().__init__()
        self.progress = ''
        self.events = deque(maxlen=16)
        self.sequence = 0

    def emit(self, record):
        message = ' '.join(record.getMessage().split())
        if record.name == 'rosout.flight_progress':
            self.progress = message
        else:
            self.sequence += 1
            self.events.append((self.sequence, message))
            self.progress = ''

    def snapshot(self):
        self.acquire()
        try:
            return self.progress, list(self.events)
        finally:
            self.release()


def status(info, running, code):
    tel = info.get('tel', {})
    gate = tel.get('gate') or {}
    seg = gate.get('seg') if tel.get('phase') == 'gate' else tel.get('phase')
    patrol = tel.get('patrol') or {}
    mode = {'dock':'停靠', 'dash':'冲刺', 'shadow':'影子'}.get(gate.get('mode') or tel.get('mode'), '后续任务')
    hint = ''
    if not running:
        return ('待机' if code is None else '已结束' if code == 0 else '仿真已中止'), hint
    if seg == 'manual':
        if patrol.get('state') in ('paused','waiting','cancelled'):
            action = '恢复' if patrol['state'] == 'paused' else '开始'
            hint = f'T {action}巡逻 · N 转{mode} · J 降落'
        else:
            hint = f'T 开始{mode} · C 清除选点 · J 降落'
    elif seg == 'patrol_review':
        hint = f'Y 回车确认进入{mode} · N 回车继续巡逻 · 方向键回手动'
    elif seg == 'commit':
        hint = '降速方案，按提示用 Y 确认 · M 回手动' if (gate.get('plan') or {}).get('need_confirm') else 'G 确认冲刺 · M 回手动'
    elif seg in ('dash','brake'):
        hint = '冲刺或制动中，暂不接受手动接管'
    elif seg == 'hold' and gate.get('mode') == 'dash':
        hint = '制动结束，等待降落'
    elif seg in AUTOMATIC:
        hint = '方向键或 M 回手动'
    elif seg == 'takeoff':
        hint = '正在起飞，等进入手动待命后再操作'
    names = dict(init='初始化',preflight='起飞预检',preflight_failed='预检拒绝',prime='准备起飞',
                 offboard_switch='切换模式',arm='解锁',takeoff='起飞',manual='手动',
                 patrol_transit='巡逻飞行',patrol_scan='巡逻扫视',patrol_review='红点复核',
                 wait='寻找目标',align='抵近对正',commit='等待冲刺',dash='冲刺',brake='制动',
                 hold='悬停',descend='降落',auto_land='自动降落')
    title = names.get(seg,seg or '初始化')
    if seg == 'manual' and patrol.get('state') == 'paused':
        title += ' · 巡逻暂停'
    if seg == 'patrol_review':
        title += ' · 轨迹 {} · {}s'.format(patrol.get('default_track_id','—'),patrol.get('remaining_s','—'))
    if seg in ('patrol_scan','patrol_transit'):
        title += ' · ' + str(patrol.get('waypoint_id',''))
    if seg == 'hold' and (gate.get('dock') or {}).get('follow'):
        title = '停靠跟随'
    return title, hint
