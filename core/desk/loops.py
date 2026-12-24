"""a member going round in circles is told once it has, while its turn goes on (desk.post: the words reach it with its next tool's output).

What counts as the same thing tried again: a run of one script (its name with the numbers taken out, so 修1.py, 修2.py are the same
script), or one command of the kit or of the shell (its first words). Tried and failed LIMIT times in a row with no success of it in
between, the member is told once; again at twice that. Whether a tool failed is what the harness says of it (ok false), or its output
saying an exit code other than 0 or a Python traceback. A call this cannot tell apart is not counted. The record keeps a line each time.
 A member can otherwise rerun one failing script or command dozens of times without noticing.
"""
import re
import sys
from pathlib import Path

from .. import events

LIMIT = 5
SCRIPT = re.compile(r'''(["'])([^"'\r\n]+\.(?:py|ps1|js|cjs|mjs|bat|cmd|sh))\1|([^\s"\'<>|&;]+\.(?:py|ps1|js|cjs|mjs|bat|cmd|sh))\b''', re.I)
KIT = re.compile(r'tool\.py["\s]+(\w+)(?:\s+(\w[\w-]*))?')
FAILED = re.compile(r'exit(?:ed with)? code[:=\s]+-?[1-9]|exit status -?[1-9]|Traceback \(most recent call last\)|命令执行失败|退出码\s*-?[1-9]', re.I)
SAID = ('这是软件发来的提醒，不是新任务。同一个办法（{what}）已经连着 {n} 次没成，最近几次的报错：\n{errors}\n'
        '别再照原样重试：换一个办法，或者把这一步缩小（只改一处，先把中间结果打印出来看清楚）。'
        '软件自带的命令可能已经能做这件事：`python {kit}/tool.py 插件名` 不带参数会列出它能做什么，先看一眼再决定要不要自己写脚本。')


RUNS_KIT = re.compile(r"""[({]?\s*(?:\w+=\S*\s+|(?:time|nohup|call|env|timeout\s+[\d.]+\w?)\s+)*["']?(?:[^"'\n]*[/\\])?(?:python[\d.]*|py)(?:\.exe)?["']?\s+(?:-[XW]\s+\S+\s+|-(?![cmXW]\s)\S+\s+)*(?:"[^"\n]*|'[^'\n]*|[^\s"']*)tool\.py\b""", re.I)   # one command, from its start
WRAPPED = re.compile(r"""\s*["']?(?:[^"'\n]*[/\\])?(?:(?:ba|z|da)?sh|pwsh|powershell|cmd)(?:\.exe)?["']?\s+(?:-(?!c)\w+(?:\s+\w+)?\s+)*?(?:-l?i?c|-Command|/[ck])\s+(["']?)(.*)\1\s*$""", re.I | re.S)
WRITTEN = re.compile(r"""<<-?\s*["']?(\w+)["']?.*?(?:\n\s*\1\b|\Z)|@(["'])\r?\n.*?(?:\n\2@|\Z)""", re.S)   # text put into a file, whatever its lines say
ONE = re.compile(r"""(?:"(?:\\.|[^"\\])*"|'[^']*'|[^"'|;&\n])+""")   # one command of a line; what is quoted stays whole
NOT_THERE = re.compile(r"""\b(?:exit(?:ed with)?(?: code| status)?|rc|退出码)\W{0,3}(?:49|9009)\b|Python was not found|找不到 Python|\bpy(?:thon)?[\d.]*(?:\.exe)?["'”’:]*\s*(?:command not found|is not recognized as|不是内部或外部命令|项识别为|[\ufffd\x80-\xff]{2,})|command not found: py|ObjectNotFound: \(py(?:thon)?[\d.]*(?:\.exe)?:""", re.I)   # \ufffd, \x80-\xff: the same words of a Chinese Windows, read in another encoding
NOT_RUN = '成员这次试了 {n} 次，软件命令没跑起来，活是它自己想办法做的。它说的话，请你自己核对一遍。'   # to the user, by the software itself
UNHEARD = ('这是软件发来的提醒，不是新任务。你敲的软件命令没有跑起来，软件没有收到，多半是这台电脑上敲 python 用不了。换成软件自己带的这一份再敲，后面照旧：\n'
           '{exe} {kit}/tool.py（路径带引号的话，在 PowerShell 里最前面加 & 和一个空格）')


PARTS = re.compile(r'\s*(?:&&|\|\||;|\n)\s*')   # a command line of several commands
EXIT_ONLY = re.compile(r'^\W*(?:exit(?:ed with)? code|exit status|退出码)[:=\s]*-?\d+\W*$', re.I)


def runs_kit(line):
    """whether this call runs a kit command, out of the shells some harnesses wrap every line in (pwsh.exe -Command "…", one of them on Windows); only looking at it is not running it."""
    line = line[:8000]   # a file of thousands of lines written by one call: its start tells
    while m := WRAPPED.match(line):
        line = m[2].replace('\\"', '"') if m[1] else m[2]
    return any(RUNS_KIT.match(x.strip()) for x in ONE.findall(WRITTEN.sub(' ', line)))


def not_there(end):
    """whether it failed for want of a Python by that name: said so, or an exit code and not a word (what the Store's stand-in does); a wrong folder or a call turned down says something else."""
    text = str(end.get('text') or '')
    return bool(NOT_THERE.search(text)) or failed(end) and all(EXIT_ONLY.match(x.strip()) for x in text.splitlines() if x.strip())


def tries_of(tool):
    """[(name, file)] for each command a shell call runs, in order: its script (numbers taken out of the name) or kit command or first words;
    file is the script's own name, to know it in an error. [] when it is none this counts."""
    out = []
    for part in filter(str.strip, PARTS.split(events.shell_command(tool))):
        # A commit message can name a script without running it.
        if re.match(r'^git\s+commit\b', part.strip()):
            out.append(('git commit', ''))
        elif kit := KIT.search(part):
            out.append((' '.join(filter(None, ('tool.py', kit.group(1), kit.group(2)))), ''))
        elif script := SCRIPT.search(part):
            name = re.split(r'[\\/]', script.group(2) or script.group(3))[-1]
            out.append((re.sub(r'\d+', '#', name), name))
        else:
            out.append((' '.join(part.split()[:2])[:60], ''))
    return list(dict.fromkeys(out))


def what_of(tool):
    """The thing a tool call tries, as a short name, or '' when it is none this counts: its kit command, else its script, else its first words."""
    tries = tries_of(tool)
    return next((n for n, _ in tries if n.startswith('tool.py')), next((n for n, f in tries if f), tries[0][0] if tries else ''))


def blamed(tries, end):
    """of the commands one line ran, the one that failed: a script its error names (a Python traceback), else what_of's."""
    text = str(end.get('text') or '')
    return next((n for n, f in tries if f and re.search(r'File "(?:[^"\n]*[\\/])?' + re.escape(f) + '"', text)), None)   # its own File line


def failed(end):
    text = str(end.get('text') or '')[-4000:]
    return end.get('ok') is False or bool(FAILED.search(text))


def first_error(end):
    """The error as the tool said it (a bare 「exit code 1」 told nothing): a traceback's last lines, else the lines saying what went wrong."""
    lines = [x.strip() for x in str(end.get('text') or '').splitlines() if x.strip() and not EXIT_ONLY.match(x.strip())]
    if any(x.startswith('Traceback') for x in lines):
        at = [x for x in lines if x.startswith('File ')]
        raised = [x for x in lines if re.match(r'[\w.]*(?:Error|Exception|Exit|Interrupt)\b', x)]   # the exception's own line, not what a command after it said
        return ' '.join(([at[-1]] if at else []) + (raised or lines)[-1:])[:300]
    wrong = [x for x in lines if re.search(r'error|错误|失败|exception|没有|不能|不认识|找不到|超过|不对|没动', x, re.I)]
    return (wrong[-1] if wrong else lines[-1] if lines else '只有退出码，没有别的输出' if str(end.get('text') or '').strip() else '没有输出')[:300]


class Watch:
    """Fed the turn's tool and tool_end events; end() gives the words to tell the member when it has gone round once too often."""

    def __init__(self, limit=LIMIT):
        self.limit, self.pending, self.fails, self.unheard, self.helped = limit, {}, {}, 0, False   # unheard: kit commands run that never came to the software

    def tool(self, event):
        if tries := tries_of(event):
            self.pending[event.get('id')] = (what_of(event), tries, runs_kit(events.shell_command(event)))

    def end(self, event, kit='.creator/kit', heard=True):   # heard: a kit command of this job has reached the software
        what, tries, kit_run = self.pending.pop(event.get('id'), (None, [], False))
        if not what:
            return None
        if kit_run and not heard and not_there(event):
            self.unheard += 1
            if not self.helped:   # told once how to; then counted like any other
                self.helped, exe = True, Path(sys.executable).as_posix()
                return dict(what='tool.py', n=1, text=UNHEARD.format(exe=f'"{exe}"' if ' ' in exe else exe, kit=kit))
        if not failed(event):   # every command of the line went through: each starts over
            for name in {what, *(n for n, _ in tries)}:
                self.fails.pop(name, None)
            return None
        what = blamed(tries, event) or what
        errors = self.fails.setdefault(what, [])
        errors.append(first_error(event))
        if len(errors) not in (self.limit, 2 * self.limit):
            return None
        return dict(what=what, n=len(errors), text=SAID.format(what=what, n=len(errors), kit=kit, errors='\n'.join(f'- {x}' for x in errors[-3:])))
