"""生成脚本只请求本机仿真服务，按键传给本次会话的伪终端。"""
import http.client
import json
import os
import select
import shutil
import unicodedata
import sys
import termios
import tty

from .interactive import command


def call(port, route, body=None):
    con = http.client.HTTPConnection('127.0.0.1',port, timeout=20)
    try:
        con.request('GET' if body is None else 'POST', route,
                    None if body is None else json.dumps(body), {'Content-Type':'application/json'})
        res = con.getresponse()
        data = json.loads(res.read())
        if res.status != 200 or not data.get('ok'):
            raise RuntimeError(data.get('error', '本机仿真请求失败'))
        return data
    finally:
        con.close()


def fit(text, width):
    result = []
    for char in ' '.join(text.split()):
        if not char.isprintable():
            continue
        width -= 0 if unicodedata.combining(char) else 2 if unicodedata.east_asian_width(char) in 'AFW' else 1
        if width < 1:
            break
        result.append(char)
    return ''.join(result)


def launch(port, ticket):
    state = call(port, '/sim/start', dict(ticket=ticket))
    run = state['run']
    print('仅控制本机三维仿真', run, '  Ctrl+C 退出终端，仿真可继续由网页控制')
    fd = sys.stdin.fileno()
    saved = termios.tcgetattr(fd) if sys.stdin.isatty() else None
    interactive = sys.stdout.isatty() and os.environ.get('TERM') != 'dumb'
    last_event = 0
    previous = ''
    try:
        if saved:
            tty.setcbreak(fd)
        while True:
            state = call(port, '/sim/state')
            if state['run'] != run:
                return 1
            for seq, message in state['events']:
                if seq > last_event:
                    print(('\r\x1b[2K' if interactive else '') + message, flush=True)
                    last_event, previous = seq, ''
            if interactive:
                yaw = state.get('yaw')
                line = '  '.join(filter(None, [state['title'], state['hint'], state['reply'],
                                      f'机头 {yaw:.1f}°' if yaw is not None else '', state['progress']]))
                current = fit(line, shutil.get_terminal_size().columns)
                if current != previous:
                    print('\r\x1b[2K'+current, end='', flush=True)
                    previous = current
            if not state['running']:
                if state['code']:
                    print('\n'+state['log'][-1400:])
                return state['code'] or 0
            if saved and select.select([fd],[],[],.15)[0]:
                key = os.read(fd, 1).decode('latin-1').lower().replace('\r','\n')
                try:
                    command(key)
                except ValueError:
                    continue
                call(port, '/sim/input', dict(run=run, key=key, segment=state['segment']))
            elif not saved:
                select.select([],[],[],.25)
    finally:
        if interactive:
            print()
        if saved:
            termios.tcsetattr(fd, termios.TCSADRAIN, saved)


if __name__ == '__main__':
    try:
        sys.exit(launch(int(sys.argv[1]),sys.argv[2]))
    except (OSError, RuntimeError, ValueError) as exc:
        sys.exit(f'仿真启动失败，请检查工作台与脚本版本。{exc}')
