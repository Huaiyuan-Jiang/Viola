"""合并同版同一处的交片意见。未知格式保持原文，不能只按时间相近或同一句话合并。"""
import json
import re
import sys

CUE = re.compile(r'([^，。：；\n]+\.srt) 第 (\d+) 条「([^」]+)」(?:有 )?(\d+) 字')
TITLE = re.compile(r'^(.+)\.(txt|docx) 第\d+行 第(\d+)条标题 写「(.+?)」，(.+)')
REPEAT = re.compile(r'^(.+\.(?:mp4|mov|mkv|wav|mp3))[： ]第 ([\d.]+) 秒和第 ([\d.]+) 秒(?:连续两遍起头，字幕都写|接连说了两遍)「(.+?)」')


def priority(line):
    if line.startswith('未核'):
        return 3
    if re.search('缺件|缺少文件|没有可出声|重录|口播轨空|连续两遍|说了两遍', line):
        return 0
    if re.search('说明.*第 ?[0-9]+ ?行|回话|交付记录', line):
        return 2
    return 1


def identity(line):
    if line.startswith('未核'):
        return None
    if line.startswith('用户要字幕每行') or '写每行最多' in line or '改为最长一行' in line:
        cues = CUE.findall(line)
        if len(cues) == 1:
            return ('字幕', *cues[0])
    m = TITLE.match(line)
    if m:
        return '标题', m[1], m[3], m[4], m[5]
    m = REPEAT.match(line)
    if m:
        return '重录', *m.groups()


def group(messages):
    groups = {}
    for line in sorted(dict.fromkeys(messages), key=priority):
        key = identity(line) or ('原话', line)
        groups.setdefault(key, []).append(line)
    out = []
    for key, lines in groups.items():
        primary = lines[0]
        if len(lines) == 1:
            out.append(primary)
        elif key[0] == '字幕':
            evidence = [s.split('，'+key[1])[0] for s in lines[1:]]
            out.append(primary+' 改完按同版字幕复核这些记录。'+'。'.join(evidence)+'。')
        elif key[0] == '标题':
            out.append(primary+' 同一句也要改在'+'、'.join(s.split(' 写「')[0] for s in lines[1:])+'，改后逐份复核。')
        else:
            out.append(primary+' 改完复核同版的这两遍录音。'+' '.join(lines[1:]))
    return out


if __name__ == '__main__':
    messages = json.loads(sys.stdin.buffer.read().decode('utf-8'))
    sys.stdout.buffer.write(json.dumps(group(messages), ensure_ascii=False).encode('utf-8'))
