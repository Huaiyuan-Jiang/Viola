"""Read text subtitle streams locally, without sending media for transcription."""

import json
import os
from pathlib import Path
import subprocess
import tempfile

from .story_input import cues, text_file

FORMATS = 'mov,matroska,avi,mpegts,mpeg,asf,flv,webm'
LOCAL = ['-v', 'error', '-protocol_whitelist', 'file', '-format_whitelist', FORMATS]
HIDE = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
TEXT = {'subrip', 'ass', 'ssa', 'webvtt', 'mov_text', 'text'}


def tracks(probe, source):
    p = subprocess.run(
        [
            probe,
            *LOCAL,
            '-select_streams',
            's',
            '-show_entries',
            'stream=index,codec_name:stream_tags=language,title',
            '-of',
            'json',
            str(source),
        ],
        capture_output=True,
        timeout=12,
        creationflags=HIDE,
    )
    if p.returncode:
        raise ValueError('无法读取片内字幕轨。可以用 --subs 指定已有字幕。')
    by_id = {}
    for row in json.loads(p.stdout).get('streams', []):
        tags = row.get('tags', {})
        lang = ' '.join(str(tags.get(k, '')) for k in ('language', 'title'))
        by_id[row['index']] = (row.get('codec_name', ''), ' '.join(lang.split())[:90])
    return by_id


def listing(probe, source):
    lines = []
    for stream, (codec, lang) in tracks(probe, source).items():
        use = f'--track {stream}' if codec in TEXT else '不支持直接读取'
        lines.append(f'轨 {stream}  {codec}  {lang}  {use}')
    return '\n'.join(lines) if lines else '没找到内嵌字幕。可用 --subs 指定已有 SRT。'


def extract(host, work, source, key, stream):
    """FFmpeg only reads local text streams. Commit a private SRT after validation."""
    name = f'story-{key}-sub-{stream}.srt'
    folder = host.store(work)
    target = host.inside(work, host.rel(work, folder / name), '片内字幕')
    if target.exists():
        if not target.is_file() or target.stat().st_nlink != 1 or not cues(text_file(target)):
            raise ValueError('已缓存的片内字幕不可用，请检查片库。')
        return target
    ff, fp = host.tools()
    codec = tracks(fp, source).get(stream, ('', ''))[0]
    if codec not in TEXT:
        raise ValueError('没找到该文字字幕轨。请先用 reel story tracks 查轨号。')
    with tempfile.NamedTemporaryFile(dir=folder, delete=False) as tmp:
        path = Path(tmp.name)
    try:
        with path.open('wb') as out:
            p = subprocess.run(
                [
                    ff,
                    '-nostdin',
                    *LOCAL,
                    '-i',
                    str(source),
                    '-map',
                    '0:' + str(stream),
                    '-fs',
                    str(8 << 20),
                    '-f',
                    'srt',
                    '-',
                ],
                stdout=out,
                stderr=subprocess.DEVNULL,
                timeout=55,
                creationflags=HIDE,
            )
        if p.returncode or path.stat().st_size >= (8 << 20) or not cues(text_file(path)):
            raise ValueError('片内字幕没能完整读出，可用 --subs 给 SRT。')
        os.replace(path, target)
    finally:
        path.unlink(missing_ok=True)
    return target
