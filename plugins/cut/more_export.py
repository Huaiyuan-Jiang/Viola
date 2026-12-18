"""cut export --codec hevc 出完以后，量一遍成片里真的是什么编码、多大、多少码率，写进回话。"""
import json
import subprocess

from .main import HIDE


def hevc_said(work, file, result):
    """回一句：成片里实测的编码、文件大小、平均码率。量不出来就照实说没量。"""
    path = work / file if file else None
    try:
        out = subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_entries', 'stream=codec_name,codec_tag_string:format=bit_rate,size',
                              '-of', 'json', str(path)], capture_output=True, timeout=20, creationflags=HIDE)
        info = json.loads(out.stdout or b'{}')
        stream = (info.get('streams') or [{}])[0]
        fmt = info.get('format') or {}
        codec, tag = stream.get('codec_name'), stream.get('codec_tag_string')
        size, rate = int(fmt.get('size') or 0), int(fmt.get('bit_rate') or 0)
    except (OSError, ValueError, subprocess.SubprocessError, TypeError):
        return '要的是 HEVC，成片的编码没量成，发出去前用 ffprobe 看一眼。'
    if codec != 'hevc':
        return f'要的是 HEVC，可成片里量出来是 {codec or "读不出"}（{result.get("encoder")} 编的），不是 HEVC。这台电脑的显卡可能不支持，换 H.264 出就去掉 --codec。'
    return (f'成片实测是 HEVC（H.265，标签 {tag}，苹果设备和剪映认得），用 {str(result.get("encoder") or "").replace("h264_", "hevc_")} 编，'
            f'{size / 1e6:.1f} MB，平均 {rate / 1e6:.2f} Mbps。有的老手机、网页播放器放不了 HEVC，发平台前确认对方收。')
