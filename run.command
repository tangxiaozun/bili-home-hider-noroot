#!/bin/bash
# Double-click on macOS; flags such as --adb-port and --serial pass through.
set -euo pipefail
cd -- "$(dirname -- "$0")"
trap 'status=$?; printf "\n按回车关闭此窗口…"; read -r _; exit "$status"' EXIT
if ! command -v python3 >/dev/null; then
  printf '请先安装 Python 3.9 或更新版本。\n' >&2
  exit 1
fi
python3 tools/bili.py doctor "$@"
printf '\n输入完整原版 APK 路径，或直接回车从手机提取：'
read -r original_apk
if [[ -n "$original_apk" ]]; then
  python3 tools/bili.py prepare "$@" --original-apk "$original_apk"
else
  python3 tools/bili.py prepare "$@"
fi
printf '\n如需首次替换原版，会丢失哔哩哔哩本地数据。\n输入 REPLACE 明确允许替换；回车仅尝试保留数据的覆盖安装：'
read -r consent
if [[ "$consent" == REPLACE ]]; then
  python3 tools/bili.py install "$@" --replace-original
else
  python3 tools/bili.py install "$@"
fi
