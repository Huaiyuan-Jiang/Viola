"""带时间轨的转写桥接：把毫秒级逐句时间戳转写（asr_doubao.py）接到 material 插件的「转写命令」上。

material 这样调：python asr_bridge_timed.py <录音或视频> <结果路径，不带扩展名>
本脚本调 asr_doubao.py（位置由环境变量 CREATOR_DOUBAO_ASR_SCRIPT 给出，没给就找本脚本旁边），默认线路，绝不加 --paygo（花钱的那条）。
也可以写 --script <转写脚本> 直接指定一份收 --out 参数的转写脚本（设置页「选择程序…」就是这样配的），这时不看环境变量也不找旁边。
它的结果 {"text","utterances":[{"text","start_time","end_time"}]}（毫秒）改写成 material 认的 <结果路径>.json：
[{"start":秒,"end":秒,"text":"..."}]，UTF-8。
没有带时间的句子，或者哪句缺起止时间，一律不写结果、非 0 退出，原因写到标准错误。出错时不换别的转写办法，不退回本机离线转写。
报错原文里的密钥会先抹掉。可选环境变量 CREATOR_ASR_TIMEOUT_S 改超时（默认 3600 秒）。
"""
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

SCRIPT_ENV, SCRIPT_NAME = 'CREATOR_DOUBAO_ASR_SCRIPT', 'asr_doubao.py'
USAGE = '用法：asr_bridge_timed.py [--script 转写脚本] <录音或视频> <结果路径不带扩展名>'


def convert(data):
    """原样结果 -> ([{"start","end","text"}], 问题)。问题不为空就不能用。"""
    items = data.get('utterances') if isinstance(data, dict) else None
    if not isinstance(items, list) or not items:
        return [], '转写跑完了，但没有带时间的句子（没有 utterances）。不能当成带时间的转写用。'
    lines, bad = [], 0
    for item in items:
        if not isinstance(item, dict) or not str(item.get('text', '')).strip():
            continue
        start, end = item.get('start_time'), item.get('end_time')
        if isinstance(start, bool) or isinstance(end, bool) or not isinstance(start, (int, float)) or not isinstance(end, (int, float)) or start < 0 or end < start:
            bad += 1
            continue
        lines.append({'start': start / 1000, 'end': end / 1000, 'text': str(item['text']).strip()})
    if bad:
        return [], f'转写结果里有 {bad} 句缺起止时间或时间不对，没有当成带时间的转写。'
    if not lines:
        return [], '转写跑完了，但句子里没有文字。'
    return lines, ''


def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    if any(a.lower().startswith('--paygo') for a in argv):
        common.say('这个桥接脚本不接受 --paygo：按量计费的线路要用户亲口点名，不能由脚本代选。')
        return 2
    given, argv = common.take_script(argv)
    if given is False or len(argv) != 2:
        common.say(USAGE)
        return 2
    audio, output = Path(argv[0]), Path(argv[1])
    if not audio.is_file():
        common.say(f'找不到要转的文件：{audio.name}')
        return 2
    script = common.given_script(given) if given else common.find_script(SCRIPT_ENV, SCRIPT_NAME)
    if not script:
        common.say(common.missing_given(given) if given else common.missing_script(SCRIPT_ENV, SCRIPT_NAME))
        return 2
    try:
        timeout = float(os.environ.get('CREATOR_ASR_TIMEOUT_S', '3600'))
    except ValueError:
        timeout = 3600.0
    code, err, raw = common.run_script(script, audio, [], timeout)   # 不带任何额外参数，所以不会有 --paygo
    if code != 0 or raw is None:
        common.say(err.rstrip())
        common.say(f'带时间的转写没做成（退出码 {code}）。没有换别的转写办法。')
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
