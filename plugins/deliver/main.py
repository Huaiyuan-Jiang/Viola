"""deliver：把成品做成交付文件（文稿、对照 PDF、分镜表、zip、PR 工程、归档）。"""
import argparse
import json
import os
import re
import sys
from pathlib import Path

from . import archive, board, compare, docs, listen, pack, pr
from .common import Bad, inside, scratch_dir, timeline_rel

HELP = '''deliver：把成品做成客户要的文件。路径都写项目文件夹里的相对路径，默认输出放进 交付/ 下面。
- deliver doc 文稿.md [--style 样式.json] [--out 交付/文稿/名字] [--bom] [--title 标题] [--keep-blanks]
  Markdown 或纯文本出 docx 和 txt（txt 用 Windows 换行）。版式用样式文件定，没有就用内置的。原稿里的空行默认不带，客户要空行加 --keep-blanks；txt 和原稿同名时不盖原稿。
- deliver fit 文案.txt --no-punc --max-line 21 --blanks 2,3,6 [--out 交付/排版.txt]  文案排版后另存并复查，保留原稿。
- deliver lint 文案.txt [--min-chars 2500] [--max-chars 3500] [--max-line 18] [--no-punc] [--blanks 2,3,6]
  标题用 --items 10 --len 30-38 逐条核字数和卖点。文案交付前一条命令查完：汉字数、空行在哪几行、哪几行带标点、哪几行太长，和要求对不上的逐条列出（不用自己写校验脚本）。
- deliver style init [--out 文稿样式.json] [--force]
  生成一份可改的文稿样式文件。
- deliver compare 清单.json [--out 对照.pdf] [--font 字体文件名]
  横版 A4 对照 PDF，左图右文字，页码和图的编号对得上。清单里每项写 image，加 pairs（原文译文对）和 lines（口播句）。
- deliver board 时间线或清单.json [--out 分镜表.xlsx] [--title 标题]
  分镜表 xlsx，每个画面片段一行，带缩略图。给 时间线/集名.json 时时间和缩略图自动填；给清单时每项写 image 或 video 加 frame。
- deliver pack 文件或文件夹… [--out 交付/包.zip] [--root 最外层文件夹名]
  打 zip：视频、图片这类已压过的只存不再压，中文文件名两个系统都不乱码。
- deliver pr 时间线.json [--out 文件夹] [--no-copy] [--allow-missing]
  出 Premiere 和达芬奇都能导入的 FCP7 XML，素材复制进同一个文件夹、路径相对，文字轨另出 srt，附怎么打开。
- deliver archive 标题 --final 成片.mp4 [--version v2] [--project 路径…] [--deliver 路径…] [--to 归档根目录] [--note 说明] [--dry-run]
  归档定稿：成片、480p 预览、工程和交付文件分开放，遇到同名会另存。deliver archive init 生成目录配置。
- deliver clips 导出/成片.mp4 1:08=说明 86=说明 [--around 3] [--out 导出/请听一下]
  请用户听一下的那几秒，前后各留几秒切成小的 .m4a，回话给好可点的链接，贴进交付说明，用户不用自己拖进度条找。
只敲 deliver 子命令 可以看那一条的用法。'''

USAGE = {
    'doc': 'deliver doc 文稿.md [--style 样式.json] [--out 交付/文稿/名字] [--bom] [--title 标题] [--keep-blanks]',
    'fit': 'deliver fit 文案.txt [--no-punc] [--max-line 字数] [--blanks 2,3,6] [--out 交付/排版.txt]',
    'lint': 'deliver lint 标题.txt --items 10 --len 30-38 [--exclude 标点] 逐条查标题和说明，或 deliver lint 文案.txt [--min-chars 字数] [--max-chars 字数] [--max-line 每行最多几个字] [--no-punc] [--blanks 2,3,6]',
    'style': 'deliver style init [--out 文稿样式.json] [--force]',
    'compare': 'deliver compare 清单.json [--out 对照.pdf] [--font 字体文件名]。清单格式：{"title": "第1话", "items": [{"image": "整理图/001.jpg", "pairs": [["原文","译文"]], "lines": ["口播一句"]}]}',
    'board': 'deliver board 时间线/集名.json [--out 分镜表.xlsx] [--title 标题] [--keep-raw "一句原因"]，或 deliver board 清单.json（每项 image 或 video 加 frame、desc、line、note）',
    'pack': 'deliver pack 文件或文件夹… [--out 交付/包.zip] [--root 最外层文件夹名]',
    'pr': 'deliver pr 时间线/集名.json [--out 文件夹] [--no-copy] [--allow-missing] [--keep-raw "一句原因"]',
    'clips': 'deliver clips 导出/成片.mp4 时间=说明 …（时间写 68、1:08 或 1分08秒，说明可不写） [--confirm 照审片员记的要本人确认的位置切] [--around 前后各留几秒，默认 3] [--out 导出/请听一下]',
    'archive': 'deliver archive 标题 --final 成片.mp4 [--version v2] [--project 路径…] [--deliver 路径…] [--to 归档根目录] [--config 配置.json] [--note 说明] [--date 2030-01-01] [--dry-run] [--no-preview] [--force]；deliver archive init [--out 归档配置.json] [--force]',
}


def plain(message):
    """argparse 的英文报错换成一句人话（比如 look gallery --format jpg 回 unrecognized arguments，cut export 回 the following arguments are required）。"""
    m = re.search(r'the following arguments are required: (.*)', message)
    if m:
        return '少写了 ' + '、'.join(x.strip() for x in m[1].split(','))
    m = re.search(r'unrecognized arguments: (.*)', message)
    if m:
        return f'不认识 {m[1].strip()}'
    m = re.search(r'argument (\S+): invalid choice: (\S+)', message)
    if m:
        return f'{m[1].split("/")[0]} 写的 {m[2]} 不是能用的那几种'
    m = re.search(r'argument (\S+): expected one argument', message)
    if m:
        return f'{m[1].split("/")[0]} 后面要跟一个值（以 - 开头的值写成 {m[1].split("/")[0]}=-…）'
    m = re.search(r'argument (\S+): invalid (\w+) value: (\S+)', message)
    if m:
        return f'{m[1].split("/")[0]} 写的 {m[3]} 不是{"整数" if m[2] == "int" else "数"}'
    return '写法不对'


class Parser(argparse.ArgumentParser):
    def __init__(self, sub, **kw):
        self._sub = sub
        super().__init__(prog=f'deliver {sub}', add_help=False, allow_abbrev=False, **kw)

    def error(self, message):
        raise Bad(f'参数写法不对：{plain(message)}。用法：{USAGE[self._sub]}')


def _doc(args, ctx):
    if not args:
        return f'用法：{USAGE["doc"]}', 1
    p = Parser('doc')
    p.add_argument('source')
    p.add_argument('--style', default='')
    p.add_argument('--out', default='')
    p.add_argument('--bom', action='store_true')
    p.add_argument('--title', default='')
    p.add_argument('--keep-blanks', action='store_true')
    a = p.parse_args(args)
    return docs.make(ctx['work'], a.source, a.out, a.style, a.bom, a.title, a.keep_blanks), 0


def _lint(args, ctx, fit=False):
    name = 'fit' if fit else 'lint'
    if not args:
        return f'用法：{USAGE[name]}', 1
    p = Parser(name)
    if fit:
        p.add_argument('--out')
    else:
        p.add_argument('--items', type=int)
        p.add_argument('--len', dest='item_len')
        p.add_argument('--exclude', choices=['标点'])
    p.add_argument('source', nargs='+')
    p.add_argument('--min-chars', type=int)
    p.add_argument('--max-chars', type=int)
    p.add_argument('--max-line', type=int)
    p.add_argument('--no-punc', action='store_true')
    p.add_argument('--blanks', default='')
    a = p.parse_args(args)
    if not fit and (a.items is not None or a.item_len or a.exclude):
        if len(a.source) != 1 or a.no_punc or a.blanks or any(x is not None for x in (a.min_chars, a.max_chars, a.max_line)):
            raise Bad('标题按一份稿逐条核。请用 deliver lint 标题.txt --items 10 --len 30-38。')
        try:
            report, passed = docs.item_lint(ctx['work'], a.source[0], a.items, a.item_len, a.exclude)
        except Bad as exc:
            raise Bad('未核。'+str(exc).removeprefix('未核。')) from None
        return report, 0 if passed else 1
    if len(a.source) > 1:
        if fit:
            raise Bad('一次只改一份文案，请用 deliver fit 文案.txt。')
        reports, passed = [], True
        for source in a.source:
            try:
                report, ok = docs.lint(ctx['work'], source, a.min_chars, a.max_chars, a.max_line, a.no_punc, a.blanks)
            except (Bad, OSError) as exc:
                report, ok = f'未核。{source} {exc}', False
            reports.append(report)
            passed &= ok
        return '\n'.join(reports), 0 if passed else 1
    params = (ctx['work'], a.source[0], a.min_chars, a.max_chars, a.max_line, a.no_punc, a.blanks)
    try:
        text, passed = docs.fit(*params, a.out) if fit else docs.lint(*params)
    except Bad as exc:
        raise Bad('未核。'+str(exc).removeprefix('未核。')) from None
    return text, 0 if passed else 1


def _style(args, ctx):
    p = Parser('style')
    p.add_argument('action', choices=['init'])
    p.add_argument('--out', default='')
    p.add_argument('--force', action='store_true')
    a = p.parse_args(args)
    return docs.init_style(ctx['work'], a.out, a.force), 0


def _compare(args, ctx):
    if not args:
        return f'用法：{USAGE["compare"]}', 1
    p = Parser('compare')
    p.add_argument('manifest')
    p.add_argument('--out', default='')
    p.add_argument('--font', default='')
    a = p.parse_args(args)
    text, lacks = compare.build(ctx['work'], a.manifest, a.out, a.font)
    return text, 1 if lacks else 0


def _is_timeline(work, rel):
    _, path = inside(work, rel, what='文件', example='时间线/第1集.json')
    try:
        data = json.loads(path.read_text(encoding='utf-8-sig'))
    except (OSError, ValueError, RecursionError) as e:   # 几千层套着的也算读不出来
        raise Bad(f'{rel} 读不出来或不是 JSON：{e}。')
    return isinstance(data, dict) and data.get('format') == 'creator-timeline'


def _board(args, ctx):
    if not args:
        return f'用法：{USAGE["board"]}', 1
    p = Parser('board')
    p.add_argument('source')
    p.add_argument('--out', default='')
    p.add_argument('--title', default='')
    p.add_argument('--keep-raw', default='')   # 有几秒换不上处理过的画面，看过没问题：写一句原因照出，和 cut export 的同一个
    a = p.parse_args(args)
    work = ctx['work']
    a.source = timeline_rel(work, a.source)
    text, bad = board.build(work, scratch_dir(ctx), a.source, a.out, not _is_timeline(work, a.source), a.title, a.keep_raw)
    return text, 1 if bad else 0


def _pack(args, ctx):
    p = Parser('pack')
    p.add_argument('paths', nargs='*')
    p.add_argument('--out', default='')
    p.add_argument('--root', default='')
    a = p.parse_args(args)
    return pack.build(ctx['work'], a.paths, a.out, a.root), 0


def _pr(args, ctx):
    if not args:
        return f'用法：{USAGE["pr"]}', 1
    p = Parser('pr')
    p.add_argument('source')
    p.add_argument('--out', default='')
    p.add_argument('--no-copy', action='store_true')
    p.add_argument('--allow-missing', action='store_true')
    p.add_argument('--keep-raw', default='')
    a = p.parse_args(args)
    return pr.build(ctx['work'], a.source, a.out, not a.no_copy, a.allow_missing, a.keep_raw), 0


def _archive(args, ctx):
    if not args:
        return f'用法：{USAGE["archive"]}', 1
    if args[0] == 'init':
        p = Parser('archive')
        p.add_argument('action')
        p.add_argument('--out', default='')
        p.add_argument('--force', action='store_true')
        a = p.parse_args(args)
        return archive.init_config(ctx['work'], a.out, a.force), 0
    p = Parser('archive')
    p.add_argument('title')
    p.add_argument('--final', required=True)
    p.add_argument('--version', default='')
    p.add_argument('--project', nargs='+', default=[])
    p.add_argument('--deliver', nargs='+', default=[])
    p.add_argument('--to', default='')
    p.add_argument('--config', default='')
    p.add_argument('--note', default='')
    p.add_argument('--date', default='')
    p.add_argument('--dry-run', action='store_true')
    p.add_argument('--no-preview', action='store_true')
    p.add_argument('--force', action='store_true')
    a = p.parse_args(args)
    emit = ctx.get('emit')
    text = archive.build(ctx['work'], a.title, a.final, a.version, a.project, a.deliver, a.to, a.config, a.note, a.date, a.dry_run, a.no_preview, a.force, ctx)
    if emit and not a.dry_run:
        emit('archived', title=a.title)
    return text, 0


def _clips(args, ctx):
    if not args:
        return f'用法：{USAGE["clips"]}', 1
    p = Parser('clips')
    p.add_argument('source')
    p.add_argument('spots', nargs='*')
    p.add_argument('--around', type=float, default=listen.AROUND)
    p.add_argument('--out', default='')
    p.add_argument('--confirm', action='store_true')
    a = p.parse_args(args)
    scratch = str(ctx.get('scratch') or '.creator/scratch').replace(chr(92), '/').strip('/')
    return listen.build(ctx['work'], a.source, a.spots, a.around, a.out, a.confirm, scratch), 0


COMMANDS = {'doc': _doc, 'lint': _lint, 'fit': lambda args, ctx: _lint(args, ctx, True), 'style': _style, 'compare': _compare, 'board': _board, 'pack': _pack, 'pr': _pr, 'archive': _archive, 'clips': _clips}


def run(args, ctx):
    if not args or args[0] in ('help', '-h', '--help'):
        return HELP, 0
    sub, rest = args[0], list(args[1:])
    if sub not in COMMANDS:
        return f'deliver 没有 {sub} 这条命令。\n{HELP}', 1
    if rest[:1] and rest[0] in ('--help', '-h', 'help') and sub in USAGE:   # 子命令后面问写法：照实打出写法、退出码 0（子命令后面跟 --help 回「参数写法不对」、退出码 1，模型当成自己写错了又多查一轮）
        return f'写法：{USAGE[sub]}', 0
    try:
        got = COMMANDS[sub](rest, ctx)
    except Bad as error:
        return scrub(error, ctx, home=True), 1
    except OSError as error:   # 文件被 Word、Excel 这类软件独占打开、没有权限、盘满：说一句人话，只写项目里的位置
        return busy(error, ctx), 1
    return (scrub(got[0], ctx), *got[1:]) if isinstance(got, tuple) else scrub(got, ctx)


def scrub(text, ctx, home=False):
    """图片库、ffprobe 的原话带着文件的完整路径：项目文件夹的前缀去掉，只留项目里的位置。出错的话另把用户目录名抹掉；
    做成了的话不抹，那里可能写着 archive --to 给的项目外的归档位置。"""
    out = str(text)
    root = Path(ctx.get('work') or '.')
    for base in {str(root), str(root.resolve()), os.path.abspath(root)}:
        for form in sorted({base, base.replace('\\', '/'), base.replace('\\', '\\\\')}, key=len, reverse=True):   # 最后一种是 repr 里的样子
            out = re.sub(re.escape(form) + r'(\\\\|[\\/])?', '', out, flags=re.I)
    if not home:
        return out
    out = re.sub(r'[A-Za-z]:[\\/]+Users[\\/]+[^\\/\s:*?"<>|]+', '~', out)
    return re.sub(r'(?<![\w.])/(?:Users|home)/[^/\s:*?"<>|]+', '~', out) if sys.platform == 'darwin' else out   # Mac 的用户目录


def busy(error, ctx):
    """读写文件出错时给 AI 和用户的一句话：只写项目里的相对位置（项目外的只写文件名），不带本机的完整路径和原始报错。"""
    where = ''
    if getattr(error, 'filename', None):
        path, work = Path(os.path.abspath(error.filename)), Path(os.path.abspath(ctx.get('work') or '.'))
        where = path.relative_to(work).as_posix() if path.is_relative_to(work) else path.name
    why = '没有权限，或者被别的软件（比如 Word、Excel、播放器）占着' if isinstance(error, PermissionError) else '读写出错'
    return f'{where or "要用的文件"} 打不开（{why}），这次没有做成。请用户关掉占着它的软件、看一下权限后再试。'
