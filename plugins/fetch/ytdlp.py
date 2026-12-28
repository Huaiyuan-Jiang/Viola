"""包一层本机的 yt-dlp：凡是 yt-dlp 自己认得的公开视频站都能取，下进工作目录的 素材/。

YouTube 直接抓网页会被 429 限流，看着像「视频没了」；跳过网页（player_skip=webpage）、换嵌入式客户端就能下，这套参数只给 YouTube 用。
别的站不加特殊参数，先交给 yt-dlp 自己认。不读用户的 yt-dlp 配置（--ignore-config），不写它的缓存（--no-cache-dir），
所以不会写到工作目录外面。用户放好的登录状态（Cookie 文件）只复制一份到临时目录里给 yt-dlp 用，用完随临时目录一起删。"""
import json
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

from . import net
from .common import OUT, Bad, checked_folder, put_new, safe_url, write_record
from .temp_folder import TempFolder

HIDE = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
HOSTS = ('youtube.com', 'youtu.be', 'bilibili.com', 'b23.tv')
DOUYIN = ('douyin.com', 'iesdouyin.com')
YOUTUBE = 'youtube:player_client=web_embedded,web_safari,tv_simply;player_skip=webpage'
VIDEO = 'bv*[vcodec^=avc1]+ba[ext=m4a]/b[ext=mp4]/bv*+ba/b'   # avc1 + m4a 剪映直接能用
AUDIO = 'ba[ext=m4a]/ba'
SAID = 4000   # 留多少 yt-dlp 的输出用来判断出了什么错
LONG = 75 * 60   # 超过这么长（秒）的像整部影视作品，软件的规矩是先问用户
INFO = 'INFO '
FIELDS = 'title,id,uploader,channel,license,copyright,webpage_url,duration,extractor_key'

DOUYIN_TEXT = ('抖音这一家这个插件不接。技术上：yt-dlp 的抖音提取器要先通过抖音的验证挑战拿到一份新的 Cookie（它的源码里这一步还是待办），'
               '这个插件不读浏览器里的 Cookie，也不去做验证。规矩上：绕过平台的验证来取视频，要不要做，要不要做由用户定，插件不替用户定。'
               '现在的办法是请用户自己把视频下好放进 素材/。')


class Unknown(Bad):
    """yt-dlp 不认这个网址。"""


NOT_INSTALLED = ('还没装下视频用的 yt-dlp（约 3 MB）。先运行小工具命令 get yt-dlp 自动装好，再运行这条命令接着下。'
                 '不要自己用 pip、winget 或别的地址装，也不要叫用户自己装。')


def program():
    """yt-dlp 的命令（列表）：PATH 上的（用户自己装的）优先，再是软件代装的那份（get yt-dlp 装在代装程序文件夹的 yt-dlp/ 里）；都没有时 Bad。测试把它换成假的。"""
    found = shutil.which('yt-dlp')
    base = os.environ.get('CREATOR_PROGRAMS_DIR', '').strip()
    mine = Path(base) / 'yt-dlp' / 'yt-dlp.pyz' if base else None   # yt-dlp 官方发布的纯 Python 版：用软件自己的 Python 跑，不用打包成 exe 的那份（杀毒软件常把它当可疑程序删掉）
    if found:
        return [found]
    if mine is not None and mine.is_file():
        return [sys.executable, '-s', '-X', 'utf8', str(mine)]   # -X utf8：不加的话它按系统代码页回中文标题和路径（-I 会把 PYTHONUTF8 一起关掉）；-s：不读用户自己装的包
    raise Bad(NOT_INSTALLED)


def known(url):
    host = (urlsplit(url).hostname or '').lower()
    return any(host == h or host.endswith('.' + h) for h in HOSTS)


def is_youtube(url):
    """主机名正好是 YouTube 的（youtube.com 和它的子域名、youtu.be），evil-youtu.example.com 这类名字里只是带了 youtu 的不算。"""
    host = (urlsplit(url).hostname or '').lower().rstrip('.')
    return any(host == h or host.endswith('.' + h) for h in ('youtube.com', 'youtu.be', 'youtube-nocookie.com'))


def kind(url):
    """'known'（YouTube、B 站）、'file'（网址以图片视频音频压缩包的扩展名结尾）、'page'（别的，交给 yt-dlp 认）。"""
    if known(url):
        return 'known'
    ext = urlsplit(url).path.rpartition('.')[2].lower()
    return 'file' if ext in net.DIRECT_EXT else 'page'


def checked_url(url):
    """能不能碰这个网址：http(s)；抖音不接；不是公网（本机、内网）的不取。YouTube、B 站只查写法，不解析。"""
    url = str(url).strip()
    parts = net.check_url(url, lookup=not known(url))
    host = (parts.hostname or '').lower()
    if any(host == h or host.endswith('.' + h) for h in DOUYIN):
        raise Bad(DOUYIN_TEXT)
    return url


def argv_for(url, out, audio=False, approved=False, cookies=None):
    """完整的命令（列表）。"""
    youtube = is_youtube(url)
    return [*program(), '--ignore-config', '--no-cache-dir', '--no-playlist', '--no-progress', '--newline', '--no-simulate',
            '--print', 'after_move:filepath', '--print', f'after_move:{INFO}%(.{{{FIELDS}}})j',
            *(['--extractor-args', YOUTUBE] if youtube else []), *(['--cookies', str(cookies)] if cookies else []),
            *([] if approved else ['--match-filters', f'duration <? {LONG}']),
            '-f', AUDIO if audio else VIDEO, *([] if audio else ['--merge-output-format', 'mp4']),
            '-P', str(out), '-o', '%(title).80s [%(id)s].%(ext)s', url]


def kill_tree(process):
    """连同 yt-dlp 起的 ffmpeg 一起停掉。只停自己起的这一棵。"""
    try:
        if os.name == 'nt':
            subprocess.run(['taskkill', '/T', '/F', '/PID', str(process.pid)], capture_output=True, timeout=15, creationflags=HIDE)
        else:
            os.killpg(process.pid, signal.SIGKILL)
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        process.kill()
        process.communicate(timeout=5)
    except (OSError, subprocess.SubprocessError, ValueError):
        pass


COOKIE_COPIES = []


def _forget_cookie_copies():
    while COOKIE_COPIES:
        try:
            os.unlink(COOKIE_COPIES.pop())
        except OSError:
            pass


def _cookies_copy(url, stage):
    """用户放好的这个站的 Cookie 文件复制一份进临时目录（yt-dlp 结束时会改写它，不能让它碰原件）。没有就是 None。"""
    path = net.cookie_path(urlsplit(url).hostname)
    if not path:
        return None
    fd, name = tempfile.mkstemp(prefix='fetch-cookies-', suffix='.txt')   # 放系统临时目录，不放进项目：项目文件夹成员读得到、也可能被打包
    with os.fdopen(fd, 'wb') as out:
        out.write(path.read_bytes())
    COOKIE_COPIES.append(name)
    return Path(name)


def download(url, work, audio=False, timeout=None, approved=False):
    """(退出码或 None=超时, 下好的文件的相对路径列表, yt-dlp 的话)。timeout=None 时一直等到下完。"""
    folder = checked_folder(work, OUT)
    with TempFolder(prefix='.fetch-', dir=folder) as temporary:
        return _download(url, work, Path(temporary), audio, timeout, approved)


def _run(argv, stage, timeout):
    try:
        process = subprocess.Popen(argv, cwd=stage, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               env={**os.environ, 'PYTHONUTF8': '1', 'PYTHONIOENCODING': 'utf-8'},   # 中文路径和标题按 UTF-8 回来
                               creationflags=HIDE | getattr(subprocess, 'CREATE_NEW_PROCESS_GROUP', 0), start_new_session=os.name != 'nt')
        out, err = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        kill_tree(process)
        return process, None, None
    finally:
        _forget_cookie_copies()   # 登录资料的临时副本用完就删
    return process, out.decode('utf-8', 'replace'), err.decode('utf-8', 'replace')


def _download(url, work, temporary, audio, timeout, approved):
    top = Path(work).absolute()
    stage = checked_folder(top, temporary, create=False)
    program()   # 没装就在这里说，先别复制登录资料
    process, out, err = _run(argv_for(url, stage, audio, approved, _cookies_copy(url, stage)), stage, timeout)
    if out is None:
        return None, [], ''
    text = out + '\n' + err
    files = []
    if process.returncode != 0:
        return process.returncode, files, text[-SAID:]
    checked_folder(top, stage, create=False)
    info = {}
    for line in out.splitlines():
        if line.startswith(INFO):
            try:
                info = json.loads(line[len(INFO):])
            except (ValueError, RecursionError):
                pass
    for line in out.splitlines():
        source = Path(line.strip())
        if source.parent != stage:
            continue
        found = source.lstat()
        if (not stat.S_ISREG(found.st_mode) or found.st_nlink != 1 or source.resolve() != Path(os.path.realpath(source.parent)) / source.name
                or stat.S_ISLNK(found.st_mode) or getattr(found, 'st_reparse_tag', 0) == 0xA0000003):   # 项目在联接后面时，看它自己这一层，不看上面各层
            raise Bad('下载结果不是素材目录里的普通文件。')
        target = checked_folder(top, OUT, create=False) / source.name
        try:
            publish = os.rename if os.name == 'nt' else put_new if sys.platform == 'darwin' else os.link
            publish(source, target)
        except FileExistsError:
            raise Bad(f'{target.name} 已存在，保留原文件。') from None
        try:
            write_record(target, url, 'yt-dlp', info=info)
        except OSError:
            pass
        files.append(target.relative_to(top).as_posix())
    return process.returncode, files, text[-SAID:]


def probe(url, work, timeout=60):
    """不下，只看：返回一段给人看的话。取不了抛 Bad（带原因和下一步）。"""
    folder = checked_folder(work, OUT)
    with tempfile.TemporaryDirectory(prefix='.fetch-', dir=folder) as temporary:
        stage = Path(temporary)
        youtube, exe = is_youtube(url), program()   # 没装就在这里说，先别复制登录资料
        cookies = _cookies_copy(url, stage)
        argv = [*exe, '--ignore-config', '--no-cache-dir', '--no-playlist', '--skip-download', '--no-warnings', '-J',
                *(['--extractor-args', YOUTUBE] if youtube else []), *(['--cookies', str(cookies)] if cookies else []), url]
        process, out, err = _run(argv, stage, timeout)
    if out is None:
        raise Bad('探测等了 60 秒没有结果，已停掉。对方可能很慢，稍后再试。')
    if process.returncode != 0:
        said = out + '\n' + err
        raise (Unknown if unsupported(said) else Bad)(explain(said, url))
    try:
        data = json.loads(out)
    except (ValueError, RecursionError):
        raise Bad('yt-dlp 没有给出能读的结果。换成视频页面本身的地址再试。') from None
    return summary(data)


def _minutes(seconds):
    seconds = int(seconds)
    return f'{seconds // 3600} 小时 {seconds % 3600 // 60} 分' if seconds >= 3600 else f'{seconds // 60} 分 {seconds % 60} 秒'


def summary(data):
    if data.get('_type') == 'playlist':
        count = len(data.get('entries') or [])
        return (f'这是一个合集或播放列表（{data.get("title") or "没有标题"}，约 {count} 个）。fetch 一次只取单个视频，'
                '请给其中一个视频本身的网址。')
    formats = data.get('formats') or []
    heights = sorted({f['height'] for f in formats if f.get('height') and f.get('vcodec') not in (None, 'none')}, reverse=True)
    manual, auto = sorted((data.get('subtitles') or {})), sorted((data.get('automatic_captions') or {}))
    lines = [f'能取。标题：{data.get("title") or "没有标题"}',
             f'站点：{data.get("extractor_key") or data.get("extractor") or "不详"}；上传者：{data.get("uploader") or data.get("channel") or "页面上没找到"}',
             '时长：' + (_minutes(data['duration']) if data.get('duration') else '没写（可能是直播）') +
             '；画面：' + (('最高 %dp（有 %s）' % (heights[0], '、'.join(f'{h}p' for h in heights[:6]))) if heights else
                         '只有声音' if formats and all(f.get('vcodec') == 'none' for f in formats) else '清晰度页面没写'),
             '字幕：' + ('人工字幕 ' + '、'.join(manual[:8]) if manual else '没有人工字幕') +
             ('；自动字幕 ' + '、'.join(auto[:6]) + ('等' if len(auto) > 6 else '') if auto else ''),
             '许可：' + (data.get('license') or '页面上没找到')]
    if data.get('is_live'):
        lines.append('这是直播，现在取不了完整的片子。')
    if any(f.get('has_drm') for f in formats):
        lines.append('有 DRM 保护的格式，这些取不了。')
    if (data.get('duration') or 0) > LONG:
        lines.append(f'注意：长度超过 {LONG // 60} 分钟，像整部影视作品。软件的规矩是下整部电影要先问用户（偏好文件夹里的「不用问.md」写了的除外），'
                     '问过了再加 --approved 取。')
    lines.append('要取就用 fetch 加这个网址（只要声音加 --audio）。')
    return '\n'.join(lines)


MOVIE_TEXT = (f'这个视频长过 {LONG // 60} 分钟，像整部影视作品，没有下。软件的规矩是下整部电影先问用户：用户在偏好文件夹的「不用问.md」里写了'
              '可以直接下、而且这一部在写明的范围里，就加 --approved 重新取；没写到的，先问用户一句（片名、来源、长度），用户同意了再加 --approved。')


def explain(said, url=''):
    """yt-dlp 出错时的人话和下一步。"""
    if re.search(r'does not pass filter', said):
        return MOVIE_TEXT
    if re.search(r'HTTP Error 429|Too Many Requests', said):
        return '对方限流了（429）：短时间请求太多。等十几分钟再试，一次只下一个；还不行就请用户在浏览器里下好放进 素材/。'
    if re.search(r'HTTP Error 412|Precondition Failed', said):
        return 'B 站风控拦下了（412）。等十几分钟再试；还不行就请用户用 B 站的下载工具或自己下好放进 素材/。'
    if re.search(r'Sign in to confirm|not a bot', said):
        return 'YouTube 要求登录确认不是机器人。这个插件不替用户登录，请用户在浏览器里下好放进 素材/。'
    if re.search(r'Cloudflare|captcha|anti-bot|Just a moment|verification challenge', said, re.I):
        return net.HUMAN_TEXT
    if re.search(r'DRM', said):
        return '这个视频有 DRM 版权保护，取不了，这个插件也不碰。请用户通过正规渠道拿到文件放进 素材/。'
    if re.search(r'HTTP Error 401|Unauthorized|[Ll]ogin|log in|[Ss]ign in|members[- ]only|[Pp]rivate video|registered users|--cookies|'
                 r'[Pp]remium|subscribers? only|confirm your age|age-restricted|authenticat', said):
        return net.login_text(url or 'https://这个站/')
    if re.search(r'geo|not available in your country|region', said, re.I):
        return '这个视频有地区限制，这台电脑所在的地区看不了。请用户用能看的方式拿到文件放进 素材/。'
    if re.search(r'is live|live event', said, re.I):
        return '这是直播，现在取不了完整的片子。等直播结束、有回放以后再试。'
    if re.search(r'Video unavailable|This video is not available|404', said):
        return '视频打不开（下架、私密或地区限制）。先在浏览器里确认链接能看。'
    if re.search(r'Unsupported URL', said):
        return 'yt-dlp 不认这个链接，换成视频页面本身的地址再试。'
    lines = [line for line in said.strip().splitlines() if line.strip() and not line.startswith(INFO)]   # 片子信息那行不是原因
    tail = [line for line in lines if 'ERROR' in line][-1:] or lines[-1:]
    return 'yt-dlp 没下成：' + (re.sub(r'https?://\S+', lambda m: safe_url(m.group()), tail[0])[:300] if tail else '下载程序没说原因就退出了，可能被系统或杀毒软件拦了') + '。检查链接和网络后再试。'


def unsupported(said):
    return bool(re.search(r'Unsupported URL', said))


def later_main(argv):
    """later.py 用：WORK 加 fetch 的参数，不设期限一直下完。"""
    from . import main
    return main.later_main(argv)
