#!/bin/bash
# 对着装好的小薇.app 查这几样，系统自带的能力、剪辑页主进程、原片留底、叫停收干净、签名和隔离标记。
# 哪一样没过都不拦后面的，结果各写一份；有没过的，最后退出码是 1。
#   bash tools/mac/checks.sh /Applications/小薇.app 输出文件夹 [安装包.dmg]
APPDIR="${1:?要给小薇.app}"; OUT="${2:?要给输出文件夹}"; DMG="${3:-}"
cd "$(dirname "$0")/../.." || exit 2
mkdir -p "$OUT"; OUT="$(cd "$OUT" && pwd)"; BAD=0
APP="$APPDIR/Contents/Resources/app"; PY="$APP/runtime/python/bin/python3"; MAIN="$APPDIR/Contents/MacOS/$(ls "$APPDIR/Contents/MacOS" | head -1)"
export PATH="$APP/runtime/python/bin:$APP/runtime/bin:$PATH" PYTHONDONTWRITEBYTECODE=1 PYTHONUTF8=1 CREATOR_TELEMETRY=off
limit() { perl -e 'alarm shift; exec @ARGV' "$@"; }
told() { echo "$1 退出码 $2：$(tail -1 "$3")"; [ "$2" = 0 ] || BAD=1; }

"$PY" -B tools/mac/check_system.py > "$OUT/check_system.txt" 2>&1; told 系统能力 $? "$OUT/check_system.txt"
ELECTRON_RUN_AS_NODE=1 "$MAIN" tools/mac/check_cut.cjs "$APP" "$OUT/films" > "$OUT/check_cut.txt" 2>&1; told 剪辑页主进程 $? "$OUT/check_cut.txt"
mkdir -p "$OUT/originals"
limit 150 "$PY" -B tools/mac/check_originals.py 演 "$APP" "$OUT/originals" > "$OUT/check_originals.txt" 2>&1; told 原片留底 $? "$OUT/check_originals.txt"
rm -rf /tmp/xw-keepsafe
if [ -f tests/test_mac_keep.py ]; then
  (cd tests && PYTHONPATH=.. CREATOR_FAKE_ONLY=1 "$PY" -B -m unittest -v test_mac_keep) > "$OUT/test_mac_keep.txt" 2>&1; told 叫停收干净 $? "$OUT/test_mac_keep.txt"
fi

{
  echo "== 用过以后签名还好不好（好的说明没往程序里写东西）"
  codesign --verify --deep --strict --verbose=2 "$APPDIR" 2>&1 | grep -v -e '^--prepared' -e '^--validated' | head -40
  codesign --verify --deep --strict "$APPDIR" >/dev/null 2>&1 && echo "签名还是好的"
  echo "== 从网上下载的包，里面每个文件都带隔离标记：自带的小程序会不会被拦"
  rm -rf /tmp/xw-q; ditto "$APPDIR" "/tmp/xw-q/小薇.app"
  xattr -r -w com.apple.quarantine "0083;$(printf %x "$(date +%s)");Safari;" "/tmp/xw-q/小薇.app"
  R="/tmp/xw-q/小薇.app/Contents/Resources/app/runtime"
  limit 25 "$R/python/bin/python3" -B -c "import cv2, numpy, PIL.Image, lxml.etree; print('Python 和库都能用')"; echo "python 退出码 $?"
  limit 25 "$R/bin/ffmpeg" -hide_banner -version | head -1; echo "ffmpeg 退出码 ${PIPESTATUS[0]}"
  rm -rf /tmp/xw-q
  echo "== 录音要的设备"; ffmpeg -hide_banner -devices 2>&1 | grep -i avfoundation || echo "没有 avfoundation"
  echo "== 更新地址（要是空的）"; cat "$APP/更新源.json"
} > "$OUT/signature.txt" 2>&1
cat "$OUT/signature.txt"
grep -q 签名还是好的 "$OUT/signature.txt" || BAD=1

# 不拖进「应用程序」，直接在安装包窗口里双击：应该先弹一句提醒，点退出就退
if [ -n "$DMG" ]; then
  hdiutil attach -nobrowse -readonly "$DMG" > /dev/null 2>&1
  open --env CREATOR_TELEMETRY=off "/Volumes/小薇/小薇.app"; sleep 9; screencapture -x "$OUT/从安装包里直接打开.png"
  osascript -e 'tell application "System Events" to key code 53' > /dev/null 2>&1; sleep 3
  echo "从安装包里直接打开，按 Esc 以后还剩几个进程：$(pgrep -f '/Volumes/小薇/小薇.app' | wc -l)" | tee "$OUT/从安装包里直接打开.txt"
  pkill -f '/Volumes/小薇/小薇.app'; sleep 2; hdiutil detach "/Volumes/小薇" -force > /dev/null 2>&1
fi
exit $BAD
