#!/bin/bash
# 走一遍用的试片：12 秒，1920x1080，30 帧，H.264 加 AAC。
# 画面是彩条加走动的数字，左上角的方块每一秒换一种颜色：剪过以后从颜色就认得出成片里放的是原片的第几秒。
# 声音是系统自带的中文人声（没有就英文，再没有就合成一段起伏的声音），混一点固定音调。
#   bash tools/mac/make_clip.sh 输出文件夹 [ffmpeg 在哪]
# 出来的是 输出文件夹/试片.mp4。ffmpeg 不给就用 PATH 里的（包里的 runtime/bin 排在前面时就是包里那份）
set -euo pipefail
OUT="${1:?要给输出文件夹}"; FF="${2:-${FFMPEG:-ffmpeg}}"
mkdir -p "$OUT"; OUT="$(cd "$OUT" && pwd)"; CLIP="$OUT/试片.mp4"
WORK="$(mktemp -d)"; trap 'rm -rf "$WORK"' EXIT

# ---- 人声 ----
SAY_ZH='大家好，这是一段检查苹果版用的试片。左上角的方块每一秒换一种颜色，中间的数字一直在走。等一下会把它剪开，去掉中间那一段，再加上字幕导出来。'
SAY_EN='Hello, this is a test clip for the Mac version. The square in the corner changes color every second, and the number keeps counting while we cut it.'
VOICE=''; TALK=''
if command -v say > /dev/null 2>&1; then
  LIST="$(say -v '?' 2> /dev/null || true)"
  # 每行是「名字  地区  # 例句」，名字里可能带空格和括号，所以从地区那里往前截
  ZH="$(printf '%s\n' "$LIST" | grep -i 'tingting' | grep 'zh_CN' | head -1 | sed -E 's/[[:space:]]+zh_CN.*$//' || true)"
  [ -n "$ZH" ] || ZH="$(printf '%s\n' "$LIST" | grep -E 'zh_(CN|TW)' | head -1 | sed -E 's/[[:space:]]+zh_(CN|TW).*$//' || true)"
  if [ -n "$ZH" ] && say -v "$ZH" -o "$WORK/voice.aiff" "$SAY_ZH" 2> /dev/null && [ "$(wc -c < "$WORK/voice.aiff")" -gt 20000 ]; then VOICE="$ZH"; TALK="$WORK/voice.aiff"
  elif say -o "$WORK/voice.aiff" "$SAY_EN" 2> /dev/null && [ "$(wc -c < "$WORK/voice.aiff")" -gt 20000 ]; then VOICE='英文'; TALK="$WORK/voice.aiff"; fi
elif command -v espeak-ng > /dev/null 2>&1; then
  if espeak-ng -v cmn -w "$WORK/voice.wav" "$SAY_ZH" 2> /dev/null || espeak-ng -w "$WORK/voice.wav" "$SAY_EN" 2> /dev/null; then VOICE='espeak-ng'; TALK="$WORK/voice.wav"; fi
fi

# ---- 画面 ----
# 数字用 testsrc 自带的，不靠字体。方块在 (20,20)，240 见方，12 种颜色一秒一换（walk.mjs 照位置和秒数核对，改这里两边一起改）
VF=''; N=0
for C in FF0000 FF8000 FFFF00 80FF00 00FF00 00FF80 00FFFF 0080FF 0000FF 8000FF FF00FF FF0080; do
  VF="${VF}drawbox=x=20:y=20:w=240:h=240:color=0x${C}:t=fill:enable='between(n\\,$((N * 30))\\,$((N * 30 + 29)))',"; N=$((N + 1))
done
# 照相机、手机拍的那样标成 BT.709，免得预览和导出各按各的认，颜色对不上
VF="${VF}scale=out_color_matrix=bt709:out_range=tv,format=yuv420p"

if [ -n "$TALK" ]; then IN=(-i "$TALK")
else IN=(-f lavfi -i "aevalsrc=0.4*sin(2*PI*(170+40*sin(2*PI*0.7*t))*t)*(0.55+0.45*sin(2*PI*3*t)):s=48000:d=12"); VOICE='合成的起伏声'; fi

make() {   # 一种编码器试一次，能成就用它
  "$FF" -hide_banner -v error -y -f lavfi -i "testsrc=size=1920x1080:rate=30:duration=12:decimals=1" "${IN[@]}" -f lavfi -i "sine=frequency=440:sample_rate=48000:duration=12" \
    -filter_complex "[0:v]${VF}[v];[1:a]aresample=48000,volume=1.5,apad,atrim=0:12[t];[2:a]volume=0.05[s];[t][s]amix=inputs=2:duration=first:normalize=0,aformat=channel_layouts=stereo[a]" \
    -map '[v]' -map '[a]' -t 12 "$@" -g 30 -pix_fmt yuv420p -colorspace bt709 -color_primaries bt709 -color_trc bt709 -c:a aac -b:a 160k -movflags +faststart "$CLIP"
}
USED=''
for E in h264_videotoolbox libx264 libopenh264; do
  case "$E" in
    libx264) ARGS=(-c:v libx264 -preset veryfast -crf 18);;
    *) ARGS=(-c:v "$E" -b:v 12M);;
  esac
  if make "${ARGS[@]}" 2> "$WORK/$E.txt"; then USED="$E"; break; fi
  echo "用 $E 没编成：$(tail -1 "$WORK/$E.txt" | cut -c1-200)"
done
[ -n "$USED" ] || { echo '试片没做成'; exit 1; }
echo "试片好了：$CLIP（$(wc -c < "$CLIP" | tr -d ' ') 字节，画面 $USED，人声 $VOICE）"
