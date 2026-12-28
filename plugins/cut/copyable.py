"""软件给成员照抄的命令：名字里不管有什么符号，贴进 cmd、Windows PowerShell、PowerShell 7、Git Bash 都原样送回来，也不多执行东西。

四种命令行认的特殊符号各不相同，没有一种引号能同时管住，所以不靠引号：命令里的特殊符号换成 _u+24_ 这样的记号（中间是这个字的编号），
字母、数字、汉字照原样。成员照抄以后，软件认命令之前先换回来（given）。换记号只在话交给成员的那一处做（told），写提示的人不用管：
- 只换软件自己写的命令。是不是软件写的，去软件自己的源码里对（written），不看这句话像不像命令：用户的字幕、口播里有 get、cut 这类词，一个字都不动；
- 成员照抄来转给同伴的命令不用认：收下的时候把照抄的样子记着（remember），同伴收到的还是那个样子。哪几个字是记号和话一起存（marked），软件重开以后也认得（reopened）；
- 没加引号的地方，照项目里真有的文件夹名、文件名和这条命令里写过的词认名字；认不出的，$ 和夹在字中间的 & 也换；
- 双引号里面，在引号里照样生效的符号都换；单引号括起来的改成双引号，cmd 不认单引号。
命令从插件名起，到句号、分号、逗号、冒号、左括号、左引号或者换行为止（引号里的、项目里真有的名字里的不算）；外面用反引号括着的，到反引号为止。别的话一个字不动。
"""
import functools
import os
import re
import shlex
from pathlib import Path

CODE = re.compile(r'_u\+([0-9a-f]{2,6})_')
QUOTES = '‘’‚‛“”„‟'   # PowerShell 把它们当引号
IN_QUOTES = set('$`%!"' + QUOTES)   # 双引号里照样生效的
FIRST = '#@~–—―'   # 只在一个词开头才特别
ENDS = '。；，：（「《“'
COMMANDS = ('command', 'cmd', 'CommandLine', 'script')   # 各家的命令写在工具参数的哪一项里
CALLED = {}   # 成员用记号写过的名字，最近的一千个
COPIED = {}   # 成员写来的话里照抄的命令，{换回原字的: 照抄的样子}，最近的一千条
ADDRESS = re.compile(rf"""https?://[^\s"'`<>》」）{ENDS}]+""")   # 网址里的 & 成员多半照原样写，跟在小工具名字后面的替他换好
VARIABLE = re.compile(r'(?<=\s)\$[A-Za-z]\w*(?=\s|`|$)')
MOST = 20000   # 项目里、临时文件夹里各最多看这么多个名字
NOTE = '（命令里像 _u+24_ 这样的记号代表一个符号，照抄就行。命令以外写到名字和字，照它们原来的样子写。）'
JOINED = re.compile(r"""(['"])[ \t]*\n\s*(?:\+[ \t]*)?[rf]{0,2}\1""")   # 一句话分几行写，行尾行头的引号
QUOTED, SINGLE = re.compile(r'"((?:\\"|[^"\n])*)"'), re.compile(r"(?<=[\s=])'[^'\n]*'(?:\"[^\"\n]*\"|'[^'\n]*')*")


def plain(c):
    """不加引号写在哪种命令行里都只是一个字。"""
    return c.isalnum() or c in '_-./:+=#@~' or c > '\x7f' and c.isprintable() and c not in QUOTES


def mark(c):
    return f'_u+{ord(c):02x}_'


def coded(name):
    """没加引号的一个名字。名字里本来就写着 _u+ 的，那个加号也换，换回来才不会认错。"""
    done = '_u_u+2b_'.join(''.join(c if plain(c) else mark(c) for c in part) for part in name.split('_u+'))
    return mark(name[0]) + done[1:] if name[:1] and name[0] in FIRST else done


def in_quotes(text, raw=False):
    """双引号里面的字：只换引号管不住的。反斜杠连着写或者在末尾，几种命令行读法不一样，也换。已经换好的记号不再换一遍；raw：名字里本来就写着 _u+ 的，那个加号也换。"""
    text = text.replace('\\"', '"')
    parts = [x for part in text.split('_u+') for x in (part, '_u_u+2b_')][:-1] if raw else re.split(r'(_u\+[0-9a-f]{2,6}_)', text)
    return ''.join(x if n % 2 else ''.join(mark(c) if c in IN_QUOTES or c == '\\' and x[i + 1:i + 2] in ('', '\\') else c for i, c in enumerate(x)) for n, x in enumerate(parts))


def back(said):
    """记号换回原来的字，别的什么也不做。"""
    def one(m):
        n = int(m[1], 16)
        return chr(n) if n < 0x110000 and mark(chr(n)) == m[0] and (not plain(chr(n)) or chr(n) in FIRST + '+') else m[0]
    return CODE.sub(one, said) if '_u+' in said else said


def remember(said):
    """成员写来的一段话里，用记号写过的名字，和照抄来的命令：从小工具的名字起，到最后一个记号所在的词为止。前面是什么字、有没有子命令都不用管，是不是命令他已经照抄出来了。"""
    def keep(kept, key, value):
        kept[key] = value
        len(kept) > 1000 and kept.pop(next(iter(kept)))
    for word in re.findall(rf"""[^\s"'`》」）{ENDS}]*_u\+[0-9a-f]{{2,6}}_[^\s"'`》」）{ENDS}]*""", said) if '_u+' in said else ():   # 用记号写过的就是一个名字：同伴转述时照旧认得，项目里还没有它也认得
        keep(CALLED, back(word), True)
    for line in said.splitlines() if tools() and ('_u+' in said or '://' in said) else ():
        starts = [m.start() for m in re.finditer(rf"""(?<![A-Za-z0-9_./\\@-])@?(?:{'|'.join(map(re.escape, tools()))})[ \t]+(?=\S)""", line)]
        for start, end in zip(starts, [*starts[1:], len(line)]):
            part = line[start:end]
            if (m := re.match(r'@?([\w-]+)[ \t]+(?:([\w-]+)[ \t]+)?(?=https?://)', part)) and (not m[2] or m.groups() in written()[1]):   # 平常话里的网址不动
                part = ADDRESS.sub(lambda m: ''.join(c if plain(c) or c == '?' else mark(c) for c in m[0]), part)
            if done := [m.end() for m in CODE.finditer(part) if back(m[0]) != m[0]]:
                part = part[:done[-1]] + re.match(rf"""(?:[^\s"'`{ENDS}]*[^\s"'`{ENDS}.,;:!?])?""", part[done[-1]:])[0]
                keep(COPIED, back(part), part)


def marked(text):
    """这段话里哪几个字是记号换回来的，和话一起存。存的是第几个字，不是记号，用户看得到的地方还是原来的字。"""
    at = set()
    for was, copied in list(COPIED.items()):
        for m in re.finditer(edge(was), text) if was in text else ():
            n = m.start()
            for i, x in enumerate(re.split(r'(_u\+[0-9a-f]{2,6}_)', copied)):
                at.update([n] if i % 2 and len(back(x)) == 1 else ())
                n += len(back(x))
    return {'marked': sorted(at)} if at else {}


def reopened(messages):
    """软件重开以后读回来的往来：照存下的位置把照抄的样子记回来。"""
    for m in messages:
        if at := set(m.get('marked') or ()):
            remember(''.join(mark(c) if i in at else c for i, c in enumerate(m['text'])))
    return messages


def given(said):
    """成员写来的字，记号换回原来的字，照抄的命令和名字记着。一段话、一条拆开的命令、一层层的记录都行。"""
    if isinstance(said, str):
        remember(said)
        return back(said)
    return [given(x) for x in said] if isinstance(said, (list, tuple)) else {k: given(v) for k, v in said.items()} if isinstance(said, dict) else said


def recorded(said, partly=False):
    """记进经过、给用户看的：记号换回原来的字。整条命令里换回来的名字加上引号，读命令的地方才认得它是一个名字；话只说到记号一半的（partly：正在一个字一个字说），那半个先不露，说到一半的名字也不记。"""
    def line(text):
        def word(m):
            if '_u+' not in m[0]:
                return m[0]
            text = given(m[0][1:-1] if m[0][0] == '"' else m[0])
            return text if m[0][0] == "'" else '"' + text.replace('"', '\\"') + '"'
        return re.sub(r"""'[^']*'|"(?:\\.|[^"\\])*"|[^\s"'|;<>()]+""", word, text)
    if isinstance(said, dict):
        return {k: [line(x) if isinstance(x, str) and ' ' in x else recorded(x) for x in v] if k in COMMANDS and isinstance(v, list) else line(v) if k in COMMANDS and isinstance(v, str) else recorded(v) for k, v in said.items()}
    if isinstance(said, (list, tuple)):
        return [recorded(x) for x in said]
    return re.sub(r'(?:_|_u|_u\+[0-9a-f]{0,6})$' if partly else r'_u\+[0-9a-f]{0,6}$', '', (back if partly else given)(said)) if isinstance(said, str) and (partly or '_u+' in said) else said


@functools.cache
def tools():
    return tuple(sorted(p.parent.name for p in Path(__file__).resolve().parents[1].glob('*/plugin.json')))


@functools.cache
def command():
    """一条命令的开头：小工具的名字，前面可以有 later 和 @。"""
    return re.compile(r"""(?:(?<=tool\.py )|(?<=tool\.py['"] )|(?<=later )|(?<=later @)|(?<![A-Za-z0-9_./\\@-])(?<![A-Za-z,.'] ))"""
                      rf"""(?:python \.creator/kit/tool\.py )?(?:later )?@?({"|".join(map(re.escape, tools()))})[ \t]+(?=\S)""")


@functools.cache
def written():
    """软件自己写过的命令，从它的源码里读：{小工具: {(命令前面写死的字, 命令开头写死的字)}}，和 {(小工具, 子命令)}。只算后面填得进名字的；写死的整句用不着换。
    反引号里整个填进去的（第 3 号 `整条命令` 在跑），前面写死的字放在 '`' 名下。"""
    heads, subs, own, home = {}, set(), {}, Path(__file__).resolve().parents[2]
    for file in [*(home / 'plugins').glob('*/**/*.py'), *(home / 'core').glob('**/*.py')]:
        code = '' if file.name.startswith('test') else JOINED.sub('', file.read_text(encoding='utf-8', errors='replace'))   # 一句话分几行写的，接起来看
        own.setdefault(file.relative_to(home).parts[1], set()).update(x or y for x, y in re.findall(r"""['"]([\w-]+)['"]|\b(\w+)=lambda""", code))   # 子命令在小工具自己的源码里单独写着，「post 的」这种平常话没有
        for m in re.finditer(r'`\{[^{}`\n]+\}`', code):   # 从反引号往回看，不从每个字往后找：源码里有很长的行
            before = re.search(r"""[^{}'"\\\n`]*$""", code[max(0, m.start() - 20):m.start()])[0]
            heads.setdefault('`', set()).update([before] if re.search(r'\w', before) else ())
        for m in command().finditer(code) if tools() else ():
            clause = re.match(rf'[^\n{ENDS}]*', code[m.end():m.end() + 400])[0]
            fixed = re.match(r"""[^{}'"\\]*""", clause)[0]
            before = re.search(r"""[^{}'"\\\n]*$""", code[max(0, m.start() - 8):m.start()])[0]
            if len(fixed) < len(clause) and len(re.findall(r'\w', before)) > 1:
                heads.setdefault(m[1], set()).add((before, m[0] + fixed))
            if (sub := re.match(r'\w[\w-]*(?=[ {])', clause)) and (re.search(r'\{| --[a-z]', clause) or re.match(r"""[^{}'"\\]* ['"]""", clause)):   # 填得进名字，或者名字接在后面
                subs.add((m[1], sub[0]))
                m[0].startswith('python ') and own.setdefault(m[1], set()).add(sub[0])   # 前面写着 tool.py 的一定是命令
    return heads, {(tool, sub) for tool, sub in subs if sub in own.get(tool, ())}


def edge(name):
    """在一段话里找一个名字：英文和数字的要整个对上，不能只对上半个词。"""
    return ('(?<![A-Za-z0-9])' if name[0].isascii() and name[0].isalnum() else '') + re.escape(name) + ('(?![A-Za-z0-9])' if name[-1].isascii() and name[-1].isalnum() else '')


def software(text, m, clause, known):
    """这条命令是不是软件自己写的：敲给 tool.py 的；和源码里哪一句连同它前面的字都对得上的；是软件真有的子命令，又带着项目里真有的名字或者选项的（同伴转述的、记录里的）。"""
    (heads, subs), sub = written(), re.match(r'\w[\w-]*', clause)
    return (bool(re.search(r"""tool\.py['"]? """, text[max(0, m.start() - 9):m.end()]))
            or any(text.startswith(head, m.start()) and text.endswith(before, 0, m.start()) for before, head in heads.get(m[1], ()))
            or bool(sub) and (m[1], sub[0]) in subs and (bool(re.search(r' --[a-z]|\$\(', clause)) or any(re.search(edge(n), clause) for n in known)))


def names(text, work, argv=()):
    """这段话里出现的、项目里真有的名字和这条命令里写过的词：(带特殊符号的，长的在前; 全部)。"""
    found, work = set(), Path(work)
    for word in map(str, [*given(list(argv)), *list(CALLED)]):
        for piece in (word, word.partition('=')[2], re.split('[@＠]', word)[0]):
            found.update([piece, *re.split(r'[\\/]', piece)])
    for top in (work, work / '.creator/scratch'):
        seen = 0
        for _, dirs, files in os.walk(top):
            dirs[:] = [d for d in dirs if not d.startswith('.')]
            found.update(dirs, files)
            seen += len(dirs) + len(files)
            if seen > MOST:
                break
    found |= {n.rpartition('.')[0] for n in found if '.' in n}
    found = {n for n in found if n in text and any(map(str.isalnum, n)) and '\n' not in n and '"' not in n}
    return sorted((n for n in found if coded(n) != n or any(c in n for c in ENDS)), key=len, reverse=True), found


def told(text, work, argv=()):
    """要给成员看的话：里面软件写的命令照抄就能用。换过的再过一遍也不变。"""
    out = text
    for was, copied in sorted((x for x in list(COPIED.items()) if x[0] in text), key=lambda x: -len(x[0])):   # 成员照抄来的，照抄的样子放回去
        out = re.sub(edge(was), lambda m, copied=copied: copied, out)
    out = safe(out, work, argv)
    return f'{out}\n{NOTE}' if len(CODE.findall(out)) > len(CODE.findall(text)) and NOTE not in out else out


def safe(text, work, argv=()):
    if not tools() or not command().search(text):
        return text

    special, known = names(text, work, argv)
    word = re.compile('|'.join(map(edge, special))) if special else None
    odd = [n for n in special if '_u+' in n]

    def place(name, line):   # 以横线开头的会被当成选项：前面写上它在哪个文件夹
        if not name.startswith('-') or line[-1:] not in ' \t"' or ' -- ' in line:
            return ''
        return '时间线/' if (Path(work) / '时间线' / f'{name}.json').is_file() else './' if (Path(work) / name).exists() else ''

    def quoted(name, line):
        return f'"{place(name, line)}{in_quotes(name, any(n in name for n in odd))}"'

    def coded_from(i, line, tick, sure):
        """从 i 起换到这条命令完：(换好的字, 到哪为止)。sure：整个都是一条命令，不用认，空格和双引号以外的符号全换。"""
        done = ''
        while i < len(text) and text[i] != '\n' and not (tick and text[i] == '`'):
            if q := QUOTED.match(text, i):
                done += quoted(q[1], line + done)
            elif not sure and (q := SINGLE.match(text, i)) and (one := whole(q[0])) is not None:
                done += q[0] if '"' in one and not re.search(r'[$`]', one) and not any(n in one for n in special) else quoted(one, line + done)   # 说明书里的 '{"参数": "值"}' 照原样
            elif word and (q := word.match(text, i)):
                done += place(q[0], line + done) + coded(q[0])
            elif text[i] in ENDS and not sure:
                break
            elif sure:
                c = text[i]
                done += c if c in ' \t"' or plain(c) and not (c in FIRST and (line + done)[-1:] in ' \t') else mark(c)
                i += 1
                continue
            else:
                near, variable = text[i - 1:i] + text[i + 1:i + 2], VARIABLE.match(text, i)   # 说明书里教人写的 $LASTEXITCODE 是真要命令行去换的
                done += mark(text[i]) if text[i] == '$' and not variable or text[i] == '&' and len(near) == 2 and not re.search(r'[\s&]', near) else text[i]
                i += 1
                continue
            i = q.end()
        return done, i
    out, i = '', 0
    while m := command().search(text, i):
        out += text[i:m.end()]
        tick = text[m.start() - 1:m.start()] == '`'
        sure = tick and any(text.endswith(before, 0, m.start() - 1) for before in written()[0].get('`', ()))   # 软件自己列出来的整条命令
        done, end = coded_from(m.end(), m[0][-1:], tick, sure)
        clause = text[m.end():end]
        i = end if done == clause or sure or software(text, m, clause, known) else m.end()
        out += done if i == end else ''
    return out + text[i:]


def whole(word):
    """一个用单引号写的词，读回原来的字。"""
    try:
        got = shlex.split(word)
    except ValueError:
        return None
    return got[0] if len(got) == 1 else None
