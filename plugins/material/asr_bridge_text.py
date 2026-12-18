"""纯文字轨的转写桥接：把 gpt-transcribe 文字转写（asr_gpt.py）接到 material 插件的「转写命令」上。

material 这样调：python asr_bridge_text.py <录音或视频> <结果路径，不带扩展名> [--keywords 词1,词2] [--prompt 背景说明]
本脚本调 asr_gpt.py（位置由环境变量 CREATOR_GPT_ASR_SCRIPT 给出，没给就找本脚本旁边），--keywords 和 --prompt 原样转给它。
也可以写 --script <转写脚本> 直接指定一份收 --out 参数的转写脚本（设置页「选择程序…」就是这样配的）。不接受 --paygo。
它的结果 {"text","segments":[{"text","start_time","end_time"}]} 改写成 material 认的 <结果路径>.json：
[{"start":秒,"end":秒,"text":"...","granularity":"segment"}]，UTF-8。segments 只是整段（约 8 分钟一段）的起止，
不是逐句时间，所以每条都标 granularity=segment，material 不会把它当成逐句毫秒时间戳。要精确时间码用 asr_bridge_timed.py。
出错时非 0 退出，原因写到标准错误；不换别的转写办法，不退回本机离线转写。报错原文里的密钥会先抹掉。
可选环境变量 CREATOR_ASR_TIMEOUT_S 改超时（默认 3600 秒）。
"""
import argparse
import json
import os
import sys
from pathlib import Path

if __package__:
    from . import bridge_common as common
else:
    import importlib.util
    _spec = importlib.util.spec_from_file_location('bridge_common', Path(__file__).resolve().parent / 'bridge_common.py')
    common = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(common)

SCRIPT_ENV, SCRIPT_NAME = 'CREATOR_GPT_ASR_SCRIPT', 'asr_gpt.py'


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError(f'命令写得不对：{message}。用法：asr_bridge_text.py [--script 转写脚本] <录音或视频> <结果路径不带扩展名> [--keywords 词1,词2] [--prompt 背景说明]')


def convert(data):
    """原样结果 -> ([{"start","end","text","granularity"}], 问题)。"""
    items = data.get('segments') if isinstance(data, dict) else None
    if not isinstance(items, list):
        return [], '转写跑完了，但结果里没有 segments。'
    lines = []
    for item in items:
        if not isinstance(item, dict) or not str(item.get('text', '')).strip():
            continue
        start, end = item.get('start_time') or 0, item.get('end_time') or 0
        if isinstance(start, bool) or isinstance(end, bool) or not isinstance(start, (int, float)) or not isinstance(end, (int, float)):
            start, end = 0, 0
        lines.append({'start': start / 1000, 'end': max(end, start) / 1000, 'text': str(item['text']).strip(), 'granularity': 'segment'})
    if not lines:
        return [], '转写跑完了，但没有可用的文字。可能是纯音乐、静音，或者声音太小。'
    return lines, ''


def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    if any(a.lower().startswith('--paygo') for a in argv):
        common.say('这个桥接脚本不接受 --paygo：按量计费的线路要用户亲口点名，不能由脚本代选。')
        return 2
    try:
        parser = Parser(add_help=False, allow_abbrev=False)
        parser.add_argument('audio')
        parser.add_argument('output')
        parser.add_argument('--keywords', default='')
        parser.add_argument('--prompt', default='')
        parser.add_argument('--script', default=None)
        args = parser.parse_args(argv)
    except ValueError as error:
        common.say(str(error))
        return 2
    audio, output = Path(args.audio), Path(args.output)
    if not audio.is_file():
        common.say(f'找不到要转的文件：{audio.name}')
        return 2
    if args.script is not None and not args.script.strip():
        common.say('--script 后面要跟转写脚本的位置。')
        return 2
    script = common.given_script(args.script) if args.script else common.find_script(SCRIPT_ENV, SCRIPT_NAME)
    if not script:
        common.say(common.missing_given(args.script) if args.script else common.missing_script(SCRIPT_ENV, SCRIPT_NAME))
        return 2
    try:
        timeout = float(os.environ.get('CREATOR_ASR_TIMEOUT_S', '3600'))
    except ValueError:
        timeout = 3600.0
    extra = (['--keywords', args.keywords] if args.keywords.strip() else []) + (['--prompt', args.prompt] if args.prompt.strip() else [])
    code, err, raw = common.run_script(script, audio, extra, timeout)
    if code != 0 or raw is None:
        common.say(err.rstrip())
        common.say(f'纯文字转写没做成（退出码 {code}）。没有换别的转写办法。')
        return code or 1
    try:
        lines, problem = convert(json.loads(raw))
    except ValueError:
        lines, problem = [], '转写脚本写出的结果不是 JSON，读不了。'
    if problem:
        common.say(problem)
        return 1
    common.write_json(output.with_name(output.name + '.json'), json.dumps(lines, ensure_ascii=False, indent=1))
    return 0


if __name__ == '__main__':
    sys.exit(main())
