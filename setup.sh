#!/usr/bin/env bash
# Install only into this checkout. Do not replace an existing flight workspace.
set -euo pipefail
cd "$(dirname "$0")"
unset PYTHONPATH
python="${PYTHON:-python3}"
profile="${1:-glass}"
case "$profile" in
    glass|unity|dxr|optics|all) ;;
    *) echo "Usage: PYTHON=python3.11 ./setup.sh [glass|unity|dxr|optics|all]" >&2; exit 2 ;;
esac
command -v curl >/dev/null || { echo '请先安装 curl' >&2; exit 1; }
if [[ ! -x .venv/bin/python ]]; then
    "$python" -c 'import sys; assert (3,11)<=sys.version_info[:2]<=(3,12), "请选择 Python 3.11 或 3.12"'
    "$python" -m venv .venv
fi
.venv/bin/python -m pip install --disable-pip-version-check -r requirements.txt
.venv/bin/python -B -m sim3d.assets "$profile"
if [[ "$profile" == glass || "$profile" == all ]]; then
    vision="${UAV_VISION:-../UAV_vision}"
    if [[ ! -e "$vision" && -z "${UAV_VISION:-}" ]]; then
        git clone --single-branch --branch feat/window-localization https://github.com/forlwow/UAV_vision.git "$vision"
        git -C "$vision" checkout --detach 0ef9df61b85c35b764a86eddb201ccc2150d6fb1
    fi
    if [[ ! -f "$vision/sim/stubs/rospy.py" || ! -f "$vision/vb09/perception/window/plugin.py" ]]; then
        echo "请用 UAV_VISION 指定带窗户检测接口的上游工作区，参阅 docs/DEPLOY.md。未改动现有目录。" >&2
        exit 1
    fi
    echo "UAV_vision: $(realpath "$vision")"
    if ! grep -q offline_session "$vision/sim/run_sim.py" || ! grep -q 'def main(offline' "$vision/gcs_gate.py"; then
        echo '当前上游支持观察台，交互飞行另需 offline_session 和离线 GCS 接口。'
    fi
fi
echo '安装完成。启动和验证方法见 docs/DEPLOY.md。'
