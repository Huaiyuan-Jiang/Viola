#!/bin/bash
# 在苹果机器上打包：摆好 小薇.app、签临时签名、做成 dmg。自动任务里跑，也能在任何一台苹果电脑上手动跑。
#   [SEQ=36] bash tools/mac/build.sh 输出文件夹 [缓存文件夹]
# SEQ 是第几个更新，版本号写成 0.1.SEQ，不给就照 shell/package.json。
# 出来的有：输出文件夹/小薇.app、输出文件夹/Viola-<版本>-mac-<芯片>-beta.dmg、输出文件夹/build.json、输出文件夹/files.txt（安装包里每个文件的 SHA-256，链接写指到哪）
set -euo pipefail
cd "$(dirname "$0")/../.."
ROOT="$PWD"; OUT="${1:?要给输出文件夹}"; CACHE="${2:-$HOME/xiaowei-mac-cache}"
ARCH="${ARCH:-$(uname -m)}"; [ "$ARCH" = x86_64 ] && ARCH=x64
mkdir -p "$OUT" "$CACHE"; OUT="$(cd "$OUT" && pwd)"; CACHE="$(cd "$CACHE" && pwd)"
say() { echo "[$(date +%H:%M:%S)] $*"; }

say "摆 .app（${ARCH}）"
rm -rf "$OUT/小薇.app"
python3 -X utf8 -B tools/make_release_mac.py --arch "$ARCH" --stage "$OUT" --tree --no-terms --cache "$CACHE" ${SEQ:+--seq "$SEQ"}
APP="$OUT/小薇.app"; RES="$APP/Contents/Resources/app"; PY="$RES/runtime/python/bin/python3"
test -x "$PY" && test -x "$RES/runtime/bin/ffmpeg" && test -f "$RES/shell/mac-boot.cjs"
VERSION="$(plutil -extract CFBundleShortVersionString raw "$APP/Contents/Info.plist")"

# 包里不带 Python 编译缓存。.app 签了名以后不许往里写，软件起的 Python 都把缓存放到用户的「资源库/Caches」（shell/mac-runtime.cjs、sitecustomize.py）
find "$APP" -type d -name __pycache__ -prune -exec rm -rf {} +

say "签临时签名：从里到外"
xattr -cr "$APP"
# 先签零散的程序和动态库，再签框架和助手，最后签整个 .app。没有苹果开发者账号，用 - 表示临时签名
find "$RES/runtime" -type f \( -perm -u+x -o -name '*.so' -o -name '*.dylib' \) -print0 | while IFS= read -r -d '' f; do
  if file -b "$f" | grep -q 'Mach-O'; then codesign --force --sign - --timestamp=none "$f" 2>/dev/null || echo "没签上 $f"; fi
done
codesign --force --deep --sign - --timestamp=none "$APP"
codesign --verify --deep --strict "$APP" && say "签名核过了"
# 能不能发给别人：许可、不许再分发的、路径和密钥。没过就停，不出包
python3 -X utf8 -B tools/make_release_mac.py --check "$APP"

say "做 dmg"
DMG="$OUT/Viola-$VERSION-mac-$ARCH-beta.dmg"; STAGE="$OUT/dmg"; rm -rf "$STAGE" "$DMG"; mkdir -p "$STAGE"
ditto "$APP" "$STAGE/小薇.app"; ln -s /Applications "$STAGE/应用程序"
[ -f "tools/mac/dmg/打不开看这里.txt" ] && cp "tools/mac/dmg/打不开看这里.txt" "$STAGE/"
[ -f "tools/mac/dmg/窗口摆放.DS_Store" ] && cp "tools/mac/dmg/窗口摆放.DS_Store" "$STAGE/.DS_Store"
(cd "$STAGE" && { find . -type f -print0 | LC_ALL=C sort -z | xargs -0 shasum -a 256 | sed 's|  \./|  |'
  find . -type l -print0 | LC_ALL=C sort -z | while IFS= read -r -d '' f; do printf -- '-> %s  %s\n' "$(readlink "$f")" "${f#./}"; done; }) > "$OUT/files.txt"
say "安装包里 $(grep -vc '^->' "$OUT/files.txt") 个文件、$(grep -c '^->' "$OUT/files.txt") 个链接"
hdiutil create -volname 小薇 -srcfolder "$STAGE" -fs HFS+ -format UDZO -imagekey zlib-level=6 -ov "$DMG" > /dev/null
rm -rf "$STAGE"
printf '{"file":"%s","version":"%s","arch":"%s","bytes":%s,"sha256":"%s","commit":"%s"}\n' "$(basename "$DMG")" "$VERSION" "$ARCH" "$(stat -f %z "$DMG")" "$(shasum -a 256 "$DMG" | cut -d' ' -f1)" "$(git rev-parse HEAD 2>/dev/null || echo '')" | tee "$OUT/build.json"
say "好了：${DMG}（$(du -h "$DMG" | cut -f1)），.app 有 $(du -sh "$APP" | cut -f1)"
