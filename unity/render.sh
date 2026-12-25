#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
export U="${U:-/mnt/e/Unity/Project/UAVGlassLab}"
editor="${UNITY_EDITOR:-/mnt/e/Unity/Editor/2022.3.62f3c1/Editor/Unity.exe}"
if [[ -e "$U/Temp/UnityLockfile" ]]; then
    echo '样板工程已在使用，请先关闭此工程。' >&2
    exit 1
fi
.venv/bin/python -B -m sim3d.assets unity
.venv/bin/python -B unity/prepare.py
dest="runs/$(date +%Y%m%d-%H%M%S)-unity"
mkdir -p "$dest"
log="$U/Output/render.log"
"$editor" -batchmode -quit -force-d3d11 -projectPath "$(wslpath -w "$U")" -executeMethod Courtyard.Render -logFile "$(wslpath -w "$log")"
if grep -Ei 'shader error|error CS[0-9]|exception:|invalid kernel|failed to compile' "$log"; then exit 1; fi
grep -E '^GLASS |Exiting batchmode successfully' "$log" >"$dest/render.log"
.venv/bin/python -B unity/check.py "$dest"
echo "$dest"
