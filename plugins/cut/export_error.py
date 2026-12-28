"""导出失败只回传可辨认的错误类别和结构化证据。"""
import sys

ENCODERS = ('h264_nvenc', 'h264_qsv', 'h264_amf', 'h264_videotoolbox', 'libx264')   # videotoolbox：Mac 上剪辑页导出也会用
REASONS = {
    '没找到 ffmpeg，导不了成片。': '导出器没有找到可用的 ffmpeg。请检查软件安装。',
    '这台电脑没有能用的显卡编码，ffmpeg 里也没有处理器编码 libx264，导不了成片。':
        '本次未找到可用的显卡编码器，ffmpeg 也未报告 libx264，出不了画面。出路：只出声音（--audio wav 或 mp3）；'
        '要出成片，告诉用户换一个带 libx264 的完整版 ffmpeg，换好后退出软件再打开，再出一次。',
    '磁盘空间不够，没有导出完。': '磁盘空间不足。请检查可用空间。',
    '编码器出错了，没有导出完。可以重启软件，或者换一档画质再试。': '编码器报错，具体原因未核。',
    '合成画面时出错了，没有导出完。': '合成画面时出错了，具体原因未核。',
    '混声音时出错了，没有导出完。': '混音失败，具体原因未核。',
    '合成成片时出错了，没有导出完。': '合成成片时出错了，具体原因未核。',
    '调整响度时出错了，没有导出。再试一次，还不行就选「保持原样」。': '调整响度失败，具体原因未核。',
}


def exit_note(code):
    if type(code) is int and -2**31 <= code < 2**32:
        return f'进程退出码为 {code}。'
    return '进程退出码未核。'


AGAIN = '你的素材和时间线都还在，没有被改动。请先完全退出软件，重新打开后再导出一次；如果还是不行，请点软件右下角的「反馈」，把这段话发给开发团队。'
NOT_UP = '这次没能导出成片，因为导出程序刚启动就退出了，退出码是 {code}。' + AGAIN
NO_LAUNCH = '这次没能导出成片，因为 Windows 没能打开导出程序（{why}）。' + AGAIN
if sys.platform == 'darwin':
    NO_LAUNCH = NO_LAUNCH.replace(' Windows ', '苹果系统')


def code_said(code):
    """退出码说给人听。Windows 自己的错误码（很大或是负数）再写一遍十六进制，查得到是什么。"""
    if sys.platform == 'darwin':   # 负数是被系统信号结束的
        return f'{code}'
    return f'{code}' + (f'（0x{code % 2**32:08X}）' if not 0 <= code < 2**31 else '')


def launch_why(error):
    if isinstance(error, FileNotFoundError):
        return '程序文件找不到了'
    if isinstance(error, PermissionError):
        return '没有权限，或者被安全软件拦下了'
    number = getattr(error, 'winerror', None) or error.errno
    return f'错误码是 {number}' if number else '没有给出原因'


def explain(result):
    if result.get('state') == 'stopped':
        return '出片已停止。'
    why = result.get('why')
    if result.get('held') is True and isinstance(why, str):   # 出片前那一道拦下来的（shell/cut/post-guard.cjs）：话是软件写好的，原样给成员
        return why
    if result.get('busy') is True:
        note = '显卡编码探测未返回可用结果，原因未核。不要加 --cpu。'
    elif result.get('needCpu') is True:   # 以前的出片程序：没有显卡编码就停下等同意。现在不用同意了
        note = '那一次是旧版出片程序在等用户同意用处理器编码；现在没有显卡编码时会自动改用处理器，直接再出一次，不用加 --cpu。'
    elif result.get('noProbe') is True:   # ffmpeg 在、配套的 ffprobe 哪里都找不到，读不了素材
        note = ('这台电脑的 ffmpeg 旁边没有 ffprobe，别处也没找到，读不了素材，没有出片，素材本身没坏。'
                '出路：告诉用户退出软件再打开，软件会在后台装上自带的完整 ffmpeg（带 ffprobe），装好再出一次；不要去改素材或时间线。')
    elif result.get('noAv1') is True:   # 挑中的 ffmpeg 没有处理器解 AV1 的解码器，又没有软件自带的那份可换
        note = ('这台电脑用的 ffmpeg 解不了 AV1 视频，没有开始出片，素材本身没坏。'
                '出路：告诉用户换一个完整版的 ffmpeg（带 libdav1d 或 libaom），换好后退出软件再打开，再出一次；急着要就先把 AV1 的素材从时间线拿掉，或换成别的编码的。')
    elif isinstance(why, str) and why.startswith(('画字没画成：', '倒放副本没做成：')):
        note = why.split('：', 1)[0] + '，具体原因未核。'
    else:
        note = REASONS.get(why, '失败原因未核。') if isinstance(why, str) else '失败原因未核。'
    found = result.get('encoders')
    if isinstance(found, list) and all(x in ENCODERS for x in found):
        note += '检测到的编码器有 ' + '、'.join(dict.fromkeys(found)) + '。' if found else '检测到的编码器列表为空。'
    elif result.get('encoder') in ENCODERS:
        note += f'本次选择了 {result["encoder"]}。'
    elif result.get('busy') or result.get('needCpu') or result.get('noEncoder'):
        note += '编码器列表未核。'
    gpu = result.get('hasDiscreteGpu')
    if type(gpu) is bool:
        note += '检测到独立显卡。' if gpu else '未检测到独立显卡。'
    elif result.get('busy') or result.get('needCpu') or result.get('noEncoder'):
        note += '有无独立显卡未核。'
    return note + exit_note(result.get('exitCode'))


def swallowed(error, op='export'):
    """cut export、cut wait 里没接住的错误：照实说是什么错、在哪一步，不只回一句笼统的「出片记录或项目路径未核」，
    那样看不出真正原因。原话里的本机路径、像密钥的长串换掉。"""
    import os
    import re
    import traceback
    words = ' '.join(str(error).split())
    words = re.sub(r'[A-Za-z]:[\\/][^\s，。；、\'"]*|/(?:Users|home)/[^\s，。；、\'"]*', '<路径>', words)
    words = re.sub(r'(?i)(token|secret|password|bearer|cookie|api[_-]?key|sk-)\S*|[A-Za-z0-9_-]{32,}', '<已隐藏>', words)[:200]
    frames = traceback.extract_tb(error.__traceback__) if error.__traceback__ else []
    here = next((f for f in reversed(frames) if f.filename.endswith('.py')), None)
    where = f'（在 {os.path.basename(here.filename)} 第 {here.lineno} 行）' if here else ''
    if isinstance(error, PermissionError):
        kind = '文件被占着或没有权限读写'
    elif isinstance(error, FileNotFoundError):
        kind = '要用的文件或文件夹不在了'
    elif isinstance(error, OSError):
        kind = '读写文件出错'
    elif isinstance(error, (RecursionError, OverflowError)):
        kind = '时间线里的数太大或嵌套太深'
    else:
        kind = '出片前的检查没通过'
    head = '没有出片' if op == 'export' else '没查到这次出片的结果'
    said = f'：{words}' if words else '，程序没有说具体原因'
    return (f'{head}，{kind}{said}{where}。'
            '这不是命令写错了；照这句话能改的先改（比如把占着文件的程序关掉、把缺的素材补回项目），'
            '改不了就把这一整句原样告诉用户。')
