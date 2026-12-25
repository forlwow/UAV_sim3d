#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
export U="${DXR_PROJECT:-/mnt/e/Unity/Project/UAVGlassDXR}"
editor="${UNITY_EDITOR:-/mnt/e/Unity/Editor/2022.3.62f3c1/Editor/Unity.exe}"
mkdir -p runs
exec 8>runs/.unity-dxr.lock
flock -w 1800 8 || exit 1
if [[ -e "$U/Temp/UnityLockfile" ]]; then
    # A crash can leave an unlocked marker. Unity handles that marker at startup.
    DXR_LOCK=$(wslpath -w "$U/Temp/UnityLockfile") WSLENV="${WSLENV:-}:DXR_LOCK" \
        powershell.exe -NoProfile -Command 'try { [IO.File]::Open($env:DXR_LOCK,"Open","ReadWrite","None").Dispose() } catch { exit 1 }' \
        || { echo "Unity 正在使用 $U" >&2; exit 1; }
fi
if [[ -d "$U/Assets" && ! -f "$U/Assets/Editor/Bootstrap.cs" ]]; then
    echo "请用 DXR_PROJECT 指向独立的空目录" >&2
    exit 1
fi
.venv/bin/python -B unity-dxr/fetch.py
mkdir -p "$U"/{Assets/Editor,Assets/Scans,Packages,ProjectSettings,Maps,Output}
cp -u unity/ProjectSettings/ProjectVersion.txt "$U/ProjectSettings/"
cp -u unity-dxr/Packages/manifest.json "$U/Packages/"
cp -u unity-dxr/Assets/Editor/*.cs "$U/Assets/Editor/"
cp -u assets/dxr/*.{fbx,hdr} "$U/Assets/Scans/"
cp -u assets/dxr/*.jpg "$U/Maps/"
run_editor() {
    local log="$U/Output/$1.log"
    local flags=(-quit)
    if [[ "$1" == Sequences/* ]]; then flags=(); fi
    shift
    "$editor" -batchmode "${flags[@]}" -force-d3d12 -projectPath "$(wslpath -w "$U")" \
        -logFile "$(wslpath -w "$log")" -executeMethod "$@" || { tail -35 "$log"; return 1; }
    if [[ ${#flags[@]} -eq 0 ]]; then
        grep -q '^STUDY stereo complete ' "$log"
    else
        grep -q 'Exiting batchmode successfully' "$log"
    fi
    if grep -aEi 'shader error|error CS[0-9]|^[a-z0-9_.]+exception:|invalid kernel|failed to compile' "$log"; then return 1; fi
}
if ! grep -q "skyReflectionSize: 2048" "$U/Assets/Daylight.asset" 2>/dev/null; then
    run_editor bootstrap Bootstrap.Check
    grep 'DXR SETUP COMPLETE' "$U/Output/bootstrap.log"
fi
# HDRP 14 opens the wizard after ten editor updates even in batch mode.
# Leave the pipeline checks and the manual menu available.
settings="$U/ProjectSettings/HDRPProjectSettings.asset"
if [[ -f "$settings" ]] && grep -q '^  m_WizardPopupAtStart: 1' "$settings"; then
    sed -i 's/^  m_WizardPopupAtStart: 1/  m_WizardPopupAtStart: 0/' "$settings"
fi
if [[ "${1:-}" == --sequence ]]; then
    job="$2"
    [[ "$job" =~ ^[0-9a-f]{24}$ && "$3" =~ ^[0-9]+$ ]]
    run_editor "Sequences/$job/editor" ResidenceDXR.Render -width 960 -spp "$3" -stereoJob "$job"
    exit 0
fi
width="${1:-3840}"
spp="${2:-384}"
views="${3:-corner,facade,canopy,open,balcony,high}"
dest="runs/$(date +%Y%m%d-%H%M%S)-hdrp"
mkdir "$dest"
run_editor render ResidenceDXR.Render -width "$width" -spp "$spp" -views "$views"
.venv/bin/python -B unity-dxr/export.py "$dest" "$U/Output/render.log" "$width" "$spp" "$views"
echo "$dest"
