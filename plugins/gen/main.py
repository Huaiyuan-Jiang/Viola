"""gen：用用户接好的服务出图、出视频、出声音，不花用户没同意的钱。

  list                                   这台电脑能用哪些服务，别的怎么接上（要用户自己接，你不要替用户安装或登录）
  models 服务 [模型] [--kind image]       看一家有哪些模型，或一个模型能设什么
  quote 服务 模型 --prompt 文字 [--ref 文件]… [--set 名字=值]… [--kind image|video|audio]
                                         报价、给报价单号，什么都不发出。只有命令行类的服务会在报价时检查参数；
                                         接口类和 MCP 类的到提交时才知道对方认不认。--ref 相对路径从项目文件夹算
  submit 报价单 [--again]                交出用户已同意的报价单（会给回一条等待命令）。软件只认用户在窗口里对那条问话的答复，
                                         你转述的话不算；视频每一单都要用户点头
                                         --again 只在用户要求一模一样再出一版时用：先重新问用户，再用原来的报价单号加 --again
  status [任务]                          每个任务到哪一步了
  keep 任务 网址或文件… [--task 对方任务号]   把经 MCP 工具做出来的结果收进项目，记下来历；没做成用 --failed "对方的原话"。
                                         结果不明的任务，用户在后台找到了这一单，也用 keep 领回来：命令行类给 --task 对方任务号
  免问范围写在用户自己的文件夹里（生成预算.json，不在项目里），只由用户自己写，你不要写或改它；视频不走免问范围。
  这个插件防的是不小心花钱，不替用户做决定：花钱前问用户、不重复交，是你要守的。
"""
import argparse
import contextlib
import json
import os
import re
import time
from pathlib import Path

from . import drive, store, web

ASK = ('先用 ask owner 问用户，问题就用下面这一行，原样照抄（末尾括号里的报价单号要留着，软件靠它认出问的是哪一单，卡上的字由软件照这一单写）：\n'
       '{question}\n'
       '用户在窗口里答复同意后跑 submit {qid}（软件自己核对用户的答复，不用你转述；问话不是软件写的这一句，用户答应了也不算）。')
QUESTION = '用{title}的{model}出{kind}，{price}；设置：{settings}；参考图：{refs}；提示词开头：{head}。可以出吗？{tag}'
AGAIN = dict(unsure='上一单扣没扣{unit}不知道，这是另外再出一单，可能多扣一次：', lost='上一单已经扣了{unit}、结果没取回来，这是另外再出一单：',
             going='上一单还没出结果，这是另外再出一单：', done='这份内容出过一版了，这是另外再出一版：')   # said first when the same content went out before
REWORDED = ('用户是答应了，可那句问话不是软件照这一单写的（价钱、模型或者设置没写，或者改过字），不算数，什么都没登记、没花钱。'
            '用 ask owner 再问一次，问题末尾带上{tag}就行，卡上的字由软件写。')
# 用户要出图出视频、可 LibTV 和即梦一家都用不了：窗口认得这句末尾的（接生成服务），会把它换成接入卡，用户在卡上自己接、自己登录（新界面 lite/home-modes.js）
CONNECT = ('用户要出图出视频、可 LibTV 和即梦你一家都用不了时：用 ask owner 问「要出视频得先接一家生成平台，接哪家？（接生成服务）」，'
           '原样照抄，末尾括号要留着，窗口会把这句换成接入卡（接 LibTV、接即梦、先不接），用户自己在卡上接好、登录，你不要替用户安装或登录。'
           '用户答「先不接」就接着做不花钱的部分（分镜、提示词、白模）。接好 LibTV 照常走 gen 报价；接的是即梦（外部工具 jimeng）时 gen 认不出、'
           '也报不了价，每次调它会扣积分的工具之前，先照要用的参数调一次，软件会拦下来、说清怎么问用户，照着用 ask owner 问，用户答应了才调。')
KINDS = dict(image='图片', video='视频', audio='声音', **{'3d': '3D 模型'})
STATE = dict(queued='已同意、登记了，还没提交（等 later 那条命令）', sending='正在提交', pending='对方在做',
             unknown='结果不明，可能已扣费，不会重发', handed='交给 MCP 工具提交了，等收结果', done='做好了', failed='没做成')


def later_line(work, job):
    """The command that sends a registered job (with result URLs added at the end, downloads them instead), to hand to `later`: the
    kit's own handle for gen's waiter (@gen) and the job file relative to the project, no path of this machine."""
    return f'later @gen {drive.path_of(work, job).relative_to(Path(work)).as_posix()}'


def held(work, j):
    """What to say about a job that already holds this content."""
    if j['state'] == 'queued':
        return f'这份内容已经登记成任务 {j["id"]}，但还没提交、没花钱。不要再报价再交，把这条原样交给 later 就会提交：\n{later_line(work, j)}'
    if j['state'] in ('unknown', 'sending'):
        return f'这份内容交过一次（任务 {j["id"]}），不要再报价再交。{drive.unsure(j)}{drive.next_step(j)}'
    if j['state'] == 'failed':
        return f'这份内容交过一次（任务 {j["id"]}），{"没取回来" if j.get("charged") == "yes" else "没做成"}（{j.get("why") or "没说原因"}），{drive.charge_words(j)}不要再报价再交。{drive.next_step(j)}'
    where = '，结果在：' + '、'.join(j['files']) if j.get('files') else ''
    return f'这份内容已经交过了（任务 {j["id"]}，{STATE.get(j["state"], j["state"])}{where}），不要再交。真要再出一版，先用 ask owner 重新问用户，问题末尾带上{store.TAG.format(j["quote"])}，用户答应后跑 submit {j["quote"]} --again。'


class Bad(Exception):
    pass


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Bad(f'命令写得不对：{message}。' + __doc__.split('\n\n', 1)[1])


def parser():
    p = Parser(prog='gen', add_help=False)
    sub = p.add_subparsers(dest='do', parser_class=lambda **kw: Parser(add_help=False, **kw))
    sub.add_parser('list')
    m = sub.add_parser('models')
    m.add_argument('service')
    m.add_argument('model', nargs='?')
    m.add_argument('--kind')
    q = sub.add_parser('quote')
    q.add_argument('service')
    q.add_argument('model')
    q.add_argument('--prompt', required=True)
    q.add_argument('--ref', action='append', default=[])
    q.add_argument('--set', action='append', default=[])
    q.add_argument('--kind', default='image', choices=list(store.KINDS))
    s = sub.add_parser('submit')
    s.add_argument('quote')
    s.add_argument('--user-said', default='')
    s.add_argument('--again', action='store_true')
    w = sub.add_parser('question')   # the desk's: how the card about this quote is worded (plugin.json order_mark)
    w.add_argument('quote')
    t = sub.add_parser('status')
    t.add_argument('job', nargs='?')
    k = sub.add_parser('keep')
    k.add_argument('job')
    k.add_argument('sources', nargs='*')
    k.add_argument('--failed', default='')
    k.add_argument('--task', default='')
    return p


def usable(desc):
    """(can it be used now: True, False or None for "depends", what to say about it)."""
    how = desc['detect']
    if how.get('command'):
        return (True, '命令行已装') if drive.start_of(desc) else (False, store.hint(desc))
    if how.get('env'):
        return (True, '找到了接口密钥') if any(os.environ.get(k) for k in how['env']) else (False, store.hint(desc))
    return None, f'如果你的工具里有名字带 {how.get("mcp")} 的 MCP 工具就能用；没有的话{store.hint(desc)}'


def pick(work, name):
    found, _ = store.services(work)
    if name not in found:
        raise Bad(f'没有叫 {name} 的服务。有：{"、".join(found) or "（一个都没有）"}。')
    return found[name]


def do_list(work, a):
    found, bad = store.services(work)
    rows = []
    for desc in found.values():
        ok, words = usable(desc)
        mark = '能用' if ok else '看情况' if ok is None else '用不了'
        rows.append(f'- {desc["name"]}（{desc["title"]}，{"、".join(desc.get("kinds") or [])}，计价单位{desc["unit"]}）：{mark}。{words}')
    if not any(usable(d)[0] for d in found.values()):
        rows.insert(0, '这台电脑上还没找到能直接用的生成服务。下面每一家后面写了要用户怎么接上。')
    return '\n'.join(rows + [f'- {b}' for b in bad] + [CONNECT])


def do_models(work, a):
    desc = pick(work, a.service)
    if desc['protocol'] == 'mcp':
        return f'{desc["title"]} 的模型用它自己的 MCP 工具查：{desc["mcp"]["models"]}。'
    if desc['protocol'] not in web.HTTP and ('model' if a.model else 'models') not in desc['cli']:
        return f'{desc["title"]} 的描述里没有查{"模型设置" if a.model else "模型清单"}的命令，去它的官网或文档看。'
    ok, words = usable(desc)
    if ok is False:
        raise Bad(f'{desc["title"]} 现在用不了。{words}')
    try:
        if desc['protocol'] in web.HTTP:
            names = web.models(desc)
            return f'{desc["title"]} 现在能出图的模型：' + ('、'.join(names) or '清单里没有名字带 image 的模型') + f'。能设什么看：{desc.get("settings_doc", "这家的官方文档")}'
        if a.model:
            got = drive.call(desc, 'model', dict(model=a.model))
            params = got.get('params') if isinstance(got, dict) else None
            return f'{a.model} 的设置：\n' + '\n'.join(
                f'- {p.get("name")}：默认 {p.get("default")}' + (f'，可选 {"/".join(map(str, p["enum"]))}' if p.get('enum') else '') + ('（必填）' if p.get('required') else '')
                for p in params or [] if isinstance(p, dict))
        rows = drive.call(desc, 'models', {})
    except (web.Answered, drive.Failed) + web.BROKEN as error:
        raise Bad(f'{desc["title"]} 的模型清单拿不到：{drive.failure_text(desc, error) if isinstance(error, drive.Failed) else drive.say(desc, str(error))}')
    rows = [r for r in drive.rows_of(rows) if isinstance(r, dict) and (not a.kind or r.get('type') == a.kind)]
    kinds = {}
    for r in rows:
        kinds.setdefault(r.get('type') or '其他', []).append(r.get('job_type') or r.get('name') or '?')
    return f'{desc["title"]} 现在有 {len(rows)} 个模型（模型名后面跟 models {a.service} 模型名 看设置）：\n' + '\n'.join(f'- {k}：{"、".join(v)}' for k, v in kinds.items())


def do_quote(work, a):
    desc = pick(work, a.service)
    ok, words = usable(desc)
    if ok is False:
        raise Bad(f'{desc["title"]} 现在用不了。{words}')
    if a.kind not in desc.get('kinds', []):
        raise Bad(f'{desc["title"]} 不出{KINDS[a.kind]}，它出：{"、".join(KINDS.get(k, k) for k in desc.get("kinds", []))}。换一家，或改 --kind。')
    params = {}
    for item in a.set:
        name, sep, value = item.partition('=')
        if not sep or not name:
            raise Bad(f'--set 要写成 名字=值，这一条不对：{item}')
        params[name] = value
    refs = []
    for ref in a.ref:
        path = (Path(work) / ref) if not Path(ref).is_absolute() else Path(ref)
        if not path.is_file():
            raise Bad(f'参考文件不存在：{ref}。相对路径从项目文件夹算起，也可以写绝对路径。')
        root, real = Path(os.path.abspath(work)).resolve(), path.resolve()
        if root in real.parents and any(part.startswith('.') for part in real.relative_to(root).parts):
            raise Bad(f'参考文件 {ref} 在 .creator 这类点开头的内部文件夹里，不能拿去上传。放进项目的普通文件夹再用。')
        refs.append(dict(path=str(path), sha256=store.file_hash(path)))
        try:
            store.check_picture(work, refs[-1])
        except store.UnsafePicture as exc:
            raise Bad(str(exc)) from exc
    fp = store.fingerprint(desc['name'], a.model, a.prompt, params, refs, a.kind)
    same = store.holding(work, fp)
    if same:
        return held(work, same[0]), 0
    if desc['protocol'] in web.HTTP:   # the free model list first: a wrong key shows up here, before anything is paid for
        try:
            web.models(desc)
        except web.Answered as error:
            if re.match(r'HTTP 401\b', str(error)):   # 403 can be a key limited to making pictures: it decides nothing
                raise Bad(f'{desc["title"]} 不认这个密钥：{drive.say(desc, str(error))} 什么都没提交、没花钱。{store.hint(desc)}')
        except web.BROKEN:
            pass   # the check only helps; it decides nothing
    q = priced(work, desc, a.model, a.prompt, params, refs, a.kind)
    qid, told = q['id'], told_price(q)
    carried = f'参考图 {len(refs)} 张（{"、".join(ref_label(work, r) for r in refs)}）找到了，提交时会一起交给服务，这一单一定要问用户。' if refs else ''
    rule = store.limits(work).get(desc['name'])
    if isinstance(rule, dict) and len({'每次', '每天'} & set(rule)) == 1:
        carried += '用户的免问范围只写了「每次」「每天」中的一个，要两个都写才生效，现在每单都要问。'
    if store.within(work, q):
        return f'报价单 {qid}：{told}。{carried}在用户写的免问范围内，可以直接 submit {qid}。'
    return f'报价单 {qid}：{told}。{carried}' + ASK.format(question=question(work, q), qid=qid)


def priced(work, desc, model, prompt, params, refs, kind):
    """The quote for this content at the service's price now, written into the project and, marked as the desk's, into the user's folder."""
    try:
        if desc['protocol'] == 'cli-json':   # a prompt the command cannot carry is refused now, not after the job is registered
            drive.line_of(desc, 'submit', dict(model=model, prompt=prompt, params=params, refs=refs))
        amount, how = drive.quote(desc, dict(model=model, prompt=prompt, params=params)) if desc['protocol'] == 'cli-json' else (None, '这家没有报价接口')
    except TimeoutError as error:
        raise Bad(f'{desc["title"]} 报价时太久没回应（{store.scrub(error)}），什么都没发出。过一会儿再报价。')
    except (drive.Failed,) + web.BROKEN as error:
        raise Bad(f'{desc["title"]} 不接受这次的写法：{drive.failure_text(desc, error)}')
    fp = store.fingerprint(desc['name'], model, prompt, params, refs, kind)
    price = dict(amount=amount, unit=desc['unit'], how=how, complete=amount is not None and not refs)   # the service's quote leaves references out
    q = dict(id='Q' + fp[:10], service=desc['name'], title=desc['title'], model=model, kind=kind, prompt=prompt, params=params,
             refs=refs, fingerprint=fp, price=price, unit=desc['unit'], at=time.time())
    store.save(store.folder(work, '.gen', 'quotes', f'{q["id"]}.json'), q)
    if store.user_folder() is not None:   # the copy a later edit of the project's quote cannot reach; without it nothing is approved
        store.save_trusted(work, 'quotes', store.marked(work, dict(q, payload_hash=store.payload_hash(q))))
    return q


def told_price(q):
    price = q['price']
    if price.get('amount') is None:
        return f'价钱查不到（{price["how"]}），会扣你账号里的{q["unit"]}'
    return f'约 {price["amount"]:g} {q["unit"]}（{price["how"]}）' + ('；这个价钱没算参考图，带上参考图实际可能更贵' if q['refs'] else '')


def question(work, q, before=''):
    """How the user is asked about a quote, the only words a yes counts for: all of it read from the quote. `before`: what became of the last job
    of the same content (AGAIN)."""
    head = ' '.join(q['prompt'].split())
    pictures = f'{len(q["refs"])} 张（{"、".join(ref_label(work, r) for r in q["refs"])}）' if q['refs'] else '没有'
    return AGAIN.get(before, '').format(unit=q['unit']) + QUESTION.format(
        title=q['title'], model=q['model'], kind=KINDS[q['kind']], price=told_price(q), settings='、'.join(f'{k}={v}' for k, v in q['params'].items()) or '都用默认',
        refs=pictures, head=head if len(head) <= 30 else head[:30] + '…', tag=store.TAG.format(q['id']))   # one line, so the question is copied whole


def before(work, fingerprint):
    """Which of AGAIN is true of the jobs that hold this content now: the one that matters most to who pays; '' when none does."""
    held = [('lost' if j.get('charged') == 'yes' else 'unsure') if store.unsure(j) or j.get('state') == 'handed' else 'done' if j.get('state') == 'done' else 'going' for j in store.holding(work, fingerprint)]
    return next((k for k in AGAIN if k in held), '')


def do_question(work, a):
    q = store.trusted_quote(work, a.quote)
    if not q or q.get('id') != a.quote or store.recheck(q):
        raise Bad(f'没有报价单 {a.quote}，或者它被改过。先跑 quote。')
    if not store.ours(work, q):   # quoted before the software was last opened, or its price written by another hand: asked of the service anew, no card shows a price nobody can vouch for
        q = priced(work, pick(work, q['service']), q['model'], q['prompt'], q['params'], [dict(path=r['path'], sha256=r['sha256']) for r in q['refs']], q['kind'])
    previous = before(work, q['fingerprint'])
    if b':' in store.KEY and not previous:
        # Both job folders can be gone. A fresh quote has the same number for the same content.
        recorded = store.used_answers(work)
        for row in reversed(store.answers(work)):
            if row['id'] not in recorded and store.asked_about(row, q) and store.yes(row['said']):
                try:
                    if not store.take(store.KEY.decode(), 'register:' + row['mac'], 0, 0):
                        previous = 'unsure'
                        break
                except OSError:
                    previous = 'unsure'
                    break
    return json.dumps(dict(text=question(work, q, previous)), ensure_ascii=False)


ELSEWHERE = ('记录里有一句对报价单 {qid} 的答应，可不是软件这次打开时记下的，这条命令核对不了是不是用户本人答的，所以什么都没登记、没花钱。在这里照着再答一次，还是核对不了。'
             '问、答、交要在软件的同一次打开里做完：小薇开着这个项目，就在小薇里重新问、用户答应后让成员提交；不开窗口，就先开 serve --state-file，重新问、answer、gen submit 三条都连着它跑。')


def do_submit(work, a, emit, outside=False):
    q = store.load(store.folder(work, '.gen', 'quotes', f'{a.quote}.json')) if store.QUOTE_ID.fullmatch(a.quote) else None
    if not q or q.get('id') != a.quote:
        raise Bad(f'没有报价单 {a.quote}。先跑 quote。')
    if store.user_folder() is None:
        raise Bad('找不到用户自己的文件夹（软件没有设 CREATOR_USER_DIR），核对不了用户的同意，什么都没登记、没花钱。请用户从软件窗口里打开项目再试。')
    for ref in q['refs']:
        if not Path(ref['path']).is_file() or store.file_hash(ref['path']) != ref['sha256']:
            raise Bad(f'参考文件报价以后变了或不见了：{ref["path"]}。重新报价。')
    desc = pick(work, q['service'])
    kept = store.trusted_quote(work, q['id'])
    if kept and not store.ours(work, kept) and not a.again and not (store.recheck(q) or store.differs(q, kept)) and store.within(work, q) and not store.refused(work, dict(q, at=kept['at'])):
        q = priced(work, desc, q['model'], q['prompt'], q['params'], q['refs'], q['kind'])   # a price anyone could have written is none to go by without asking: the service is asked again, and what it says is what the limits are held to
    try:
        # the day's amounts are shared by every project: the user's lock first, then the project's (always in this order)
        with store.locked_user(store.BUDGET_LOCK), store.locked(work, 'submit.lock'):   # checking, using up the day's amount and registering are one step
            trusted = store.trusted_quote(work, q['id'])
            wrong = store.recheck(q) or (store.differs(q, trusted) if trusted else ['找不到报价时记在用户文件夹里的那一份'])
            if wrong:
                raise Bad(f'报价单 {q["id"]} 报价以后被改过（{"、".join(wrong) if isinstance(wrong, list) else wrong}），软件不登记、什么都没花。重新报价。')
            same = store.holding(work, q['fingerprint'])
            if same and not a.again:
                raise Bad(held(work, same[0]))
            # every job of this content, the project's and the trusted ones in the user's folder (a lost or restored job file hides none)
            mine = list({j.get('id'): j for j in store.trusted_jobs(work) + store.jobs(work) if j.get('fingerprint') == q['fingerprint']}.values())
            yes = None
            fresh = dict(q, at=min(q.get('at', trusted['at']), trusted['at']))   # a quote moved later cannot stay fresh longer
            if a.again or not store.within(work, fresh) or not store.ours(work, trusted):   # only the user's own answer in the window counts, as the host recorded it
                after = max((j.get('approved_t', 0) for j in mine), default=0) if a.again else 0
                words = [question(work, trusted, b) for b in AGAIN] + ([] if a.again else [question(work, trusted)])
                yes = store.approval(work, dict(q, at=trusted['at']), after, store.used_answers(work), words)   # no yes from before the quote
                if not yes and outside and store.approval(work, dict(q, at=trusted['at']), after, store.used_answers(work), words, True):   # answered for another opening of the software: asking once more here would go round for ever
                    emit('elsewhere', quote=q['id'])
                    raise Bad(ELSEWHERE.format(qid=q['id']))
                if not yes:
                    raise Bad(REWORDED.format(tag=store.TAG.format(q['id'])) if store.reworded(work, dict(q, at=trusted['at']), after, words) else '这一单要用户点头：先用 ask owner 问（问题用报价时给的那一行，原样照抄），等用户在窗口里答复同意，再跑 submit。'
                              '软件只认用户自己的答复，你转述的话不算；软件关掉重开以前答的，也要再问一次。' + ('再交一版必须重新问。' if a.again else '') + ('视频每一单都要问。' if q.get('kind') == 'video' else ''))
            elif store.refused(work, dict(q, at=trusted['at'])):   # inside the no-ask limits, but the user said no to this very quote
                raise Bad(f'用户对报价单 {q["id"]} 说了不（或撤回了），软件不登记、什么都没花。要出的话重新问用户。')
            tries = len(mine)   # failed ones too: every submission gets its own id, never one already used here or in the user's folder
            prefix = f'{store.proj_hash(work)}:'   # nor one the day's book still holds when the job folders were put back without it
            book_ids = {k.split(':', 1)[1] for rows in store.daily().values() if isinstance(rows, dict) for k in rows if k.startswith(prefix)}
            while True:
                jid = 'J' + q['fingerprint'][:10] + (f'-{tries + 1}' if tries else '')
                if (jid not in book_ids and not os.path.lexists(store.ledger(work, 'jobs', f'{jid}.json'))
                        and not os.path.lexists(drive.path_of(work, dict(id=jid)))):
                    break
                tries += 1
            how = dict(by='用户', answer=yes['id'], said=yes['said'], digest=yes['digest'], asked=yes['asked']) if yes else dict(by='免问范围', said='')
            job = dict(q, id=jid, quote=q['id'], protocol=desc['protocol'], state='queued', approval=how,
                       approved_at=time.strftime('%Y-%m-%d %H:%M:%S'), approved_t=time.time())
            if desc['protocol'] == 'mcp':
                job.update(state='handed', key=f'creator-{q["fingerprint"][:32]}-run{tries + 1}')   # a second version needs its own key
            job['payload_hash'] = store.payload_hash(job)
            try:
                refs = [store.snapshot(work, jid, n, ref) for n, ref in enumerate(q['refs'])]   # what is sent later is this copy
            except store.UnsafePicture as exc:
                raise Bad(str(exc)) from exc
            except (store.Changed, OSError):
                raise Bad('参考文件报价以后变了或读不出来。重新报价。')
            row = dict({k: job[k] for k in ('id', 'quote', 'service', 'model', 'kind', 'prompt', 'params', 'price', 'fingerprint',
                                            'payload_hash', 'approval', 'approved_at', 'approved_t')},
                       refs=refs, at=trusted['at'], consumed=False, revoked=False, charged=None)
            if yes:
                try:
                    fresh = store.take(store.KEY.decode(), 'register:' + yes['mac'])
                except OSError:
                    raise Bad('没能和小薇窗口或后台服务核对这次同意有没有用过，这一单没有登记，也没有花钱。请重新打开软件再问用户。')
                if not fresh:
                    raise Bad(f'这次同意已经用过，上一单可能已经扣费。用 ask owner 重新问，问题末尾带上{store.TAG.format(q["id"])}，同意后再交。')
            register(work, job, store.marked(work, row))
    except store.Busy:
        raise Bad('另一位同伴正在交单，过几秒再跑同一条 submit。')
    except OSError:
        raise Bad('登记没写成（用户文件夹或项目里的 生成 文件夹写不进去），这一单没有登记、没有提交、没花钱。请用户看一下磁盘和文件夹的权限再试。')
    emit('submit', job=jid, service=q['service'], model=q['model'], price=q['price'], by=job['approval']['by'])
    if desc['protocol'] == 'mcp':
        tool = desc['mcp']['submit'][q['kind']]   # a tool for every kind it makes: checked when the description loads
        names = [Path(os.path.relpath(r['path'], work)).as_posix() if Path(r['path']).resolve().is_relative_to(Path(work).resolve()) else Path(r['path']).name for r in q['refs']]
        shown = '；'.join(f'{name}（SHA-256 开头 {snap["sha256"][:12]}，登记时存下的副本：{snap["snap"]}）' for name, snap in zip(names, refs)) or '没有'
        return (f'已登记任务 {jid}（软件不替你提交）。MCP 提交由你手动执行：软件交出以后，没法再核对用户有没有撤回、参考图有没有被换，'
                f'提交前先看用户最新的答复，用户说了不就不要交。现在用 {desc["title"]} 的 MCP 工具 {tool} 提交一次：\n'
                f'- {desc["mcp"]["key_arg"].get(tool, "idempotency_key")}：{job["key"]}（重试也用这个键，对方就不会建第二单；不要拿它做 run=false 的预检）\n'
                f'- 模型：{q["model"]}\n- 提示词：{q["prompt"]}\n- 设置：{"、".join(f"{k}={v}" for k, v in q["params"].items()) or "都用默认"}\n'
                f'- 参考图：{shown}（要先按这家的上传工具传上去。以登记时存下的副本为准，传那个副本；原图后来改过、重新导出过的不要拿来顶替）\n'
                f'提交后用 {desc["mcp"].get("status", "它的查进度工具")} 查进度。结果出来跑 keep {jid} 结果网址 --task 对方任务号；'
                f'对方拒了跑 keep {jid} --failed "对方的原话"。没拿到答复就先查原任务，不要换键重交。')
    return (f'已登记任务 {jid}：还没提交，也还没花钱。把下面这条原样交给 later 才会提交（不要自己直接跑；路径在软件自己的文件夹里是正常的，不用打开）：它会提交一次、等结果、下载进项目，跑完软件会叫你。\n'
            + later_line(work, job))


def register(work, job, row):
    """Write a new job down, holding the user's lock: the day's amount first, then the trusted record, then the project's job file
    (the one the waiter sends from). A write cut short undoes what came before it, so there is never a job that can be sent but is
    not counted; if even the undoing fails, the amount stays counted (the safe side)."""
    store.mark_daily(work, job)
    try:
        store.save_trusted(work, 'jobs', row)
    except BaseException:
        with contextlib.suppress(OSError, store.UnsafePath):
            store.mark_daily(work, job, 'no')
        raise
    try:
        store.save(drive.path_of(work, job), job)
    except BaseException:
        with contextlib.suppress(OSError, store.UnsafePath):
            store.save_trusted(work, 'jobs', dict(row, revoked=True, charged='no'))
            store.mark_daily(work, job, 'no')
        raise


def do_status(work, a):
    rows = [j for j in store.jobs(work) if not a.job or j['id'] == a.job]
    if a.job and not rows:
        raise Bad(f'没有任务 {a.job}。')
    out = []
    for j in rows:
        line = f'- {j["id"]}：{j["title"]} {j["model"]}，{STATE.get(j["state"], j["state"])}' + (f'；{j["why"]}' if j.get('why') else '')
        line += f'；{drive.charge_words(j)}' if j['state'] == 'failed' else ''
        line += f'；结果：{"、".join(j["files"])}' if j.get('files') else ''
        line += f'\n  {drive.next_step(j)}' if store.unsure(j) else ''
        line += f'\n  提交用这条交给 later：{later_line(work, j)}' if j['state'] == 'queued' else ''
        out.append(line)
    return '\n'.join(out) or '还没有生成任务。'


def ref_label(work, ref):
    """问用户同意时怎么称呼这张参考图：项目里的只写文件名；项目外面的写完整路径并说明，免得被当成项目里的图点了同意。"""
    real = Path(ref['path']).resolve()
    root = Path(os.path.abspath(work)).resolve()
    return real.name if root in real.parents else f'{real}（在项目文件夹外面）'


def do_keep(work, a, emit):
    job = store.load(drive.path_of(work, dict(id=a.job))) if store.JOB_ID.fullmatch(a.job) else None
    if not job or job.get('id') != a.job:
        raise Bad(f'没有任务 {a.job}。')
    trusted = store.trusted_job(work, a.job)   # the user's own record of what was approved; a job file the project holds alone proves nothing
    if not trusted or trusted.get('revoked') or store.differs(job, trusted, ('service', 'model', 'kind', 'prompt', 'fingerprint')):
        raise Bad(f'任务 {a.job} 在用户自己的文件夹里没有对得上的登记，不收它的结果。只有用 submit 交出去的任务才能 keep。')
    if store.fake_only() and job.get('service') not in store.services(work)[0]:
        raise Bad('这是测试或自查运行，不从真实的生成服务收结果（只认写明是测试替身的服务）。')
    path = drive.path_of(work, job)
    if job['state'] != 'handed' and not store.unsure(job):
        raise Bad(f'keep 只用于还在等收结果的 MCP 任务，或结果不明、用户去后台核实过的任务。任务 {job["id"]} 现在是「{STATE.get(job["state"], job["state"])}」，不能改。')
    if a.failed:
        if job['state'] != 'handed':
            raise Bad(f'--failed 只用于交给 MCP 工具、对方拒了的任务。任务 {job["id"]} 现在是「{STATE[job["state"]]}」，不能改。')
        desc = store.services(work)[0].get(job['service']) or dict(title=job['title'])
        job.update(state='failed', charged='unknown', why=drive.say(desc, a.failed))
        store.save(path, job)
        emit('failed', job=job['id'], why=job['why'])
        return f'记下了：任务 {job["id"]} 没做成，{job["why"]} {drive.charge_words(job)}同样的内容还占着，不会被当成没交过。'
    if a.task:   # the service's own job number, read by the user from its records
        job['remote'] = sorted(set(job.get('remote') or []) | {a.task})
        check = "请用户核对这是同一份提示词的那一单：给错了号，别人的结果会记成这一单的。"
        if job['state'] != 'handed' and not a.sources:
            if job.get('protocol') in web.HTTP:
                raise Bad(f'{job["title"]} 没有任务号可查。让用户从它的后台下载，再跑 keep {job["id"]} 文件路径。')
            job.update(state='handed' if job.get('protocol') == 'mcp' else 'pending', why='用户在后台找到了这一单', claimed=a.task)
            job.pop('fetched', None)
            store.save(path, job)
            if job.get('protocol') == 'mcp':
                return f'记下了对方任务号 {a.task}。{check}用 {job["title"]} 的查进度工具看它，结果出来跑 keep {job["id"]} 结果网址。'
            return f'记下了对方任务号 {a.task}。{check}把这条原样交给 later，它只查这一单、下载结果，不会再提交（对方记录里带提示词的话，对不上就不收）：\n{later_line(work, job)}'
    if not a.sources:
        raise Bad('keep 后面要写结果的网址或文件；没做成就用 --failed "原因"。')
    try:
        why = drive.collect(work, job, path, a.sources, budget=75)   # one budget for all: at most a third more (one read), inside two minutes
    except TimeoutError:
        raise Bad(f'这个结果太大，75 秒没下载完。{kept(job)}用 later 交给软件下载，把还没收的结果网址原样照抄在这条命令最后：\n{later_line(work, job)} "结果网址"')
    if why:
        raise Bad(f'这一个没收成（{why}）。{kept(job)}任务还在等收结果。过一会儿再 keep 没收成的那个；对方的链接过期了就让用户去 '
                  f'{job["title"]} 的后台下载，再用 keep {job["id"]} 文件路径 收进来。')
    job.update(state='done', why='')
    store.save(path, job)
    emit('kept', job=job['id'], files=job['files'])
    return f'收好了：{"、".join(job["files"])}。旁边的同名 .json 记着来历。'


def kept(job):
    return f'已经收进来的：{"、".join(job["files"])}。' if job.get('files') else '什么都没收进来。'


def run(args, ctx):
    work = ctx.get('work') or '.'
    emit = ctx.get('emit') if callable(ctx.get('emit')) else (lambda kind, **f: None)
    store.hold(ctx.get('spend_key'))
    if list(args[:1]) == ['help'] or set(args) & {'-h', '--help'}:
        return __doc__.split('\n\n', 1)[1], 0
    try:
        for kind, fields in store.unsent_events(work):
            emit(kind, **fields)
        a = parser().parse_args(list(args))
        if not a.do:
            raise Bad(__doc__.split('\n\n', 1)[1])
        plain = dict(list=do_list, models=do_models, quote=do_quote, question=do_question, status=do_status)
        out = plain[a.do](work, a) if a.do in plain else do_submit(work, a, emit, ctx.get('outside')) if a.do == 'submit' else do_keep(work, a, emit)   # outside: the user's command line, no desk
        text, code = out if isinstance(out, tuple) else (out, 0)
    except (Bad, drive.Failed, store.UnsafePath) as error:
        text, code = str(error), 1
    return text, code   # not scrubbed as a whole: the user's prompt must reach the service and the user exactly as written
