"""MiniMax 语音合成（官方 HTTP 接口 t2a_v2，Key 放 插件密钥/minimax.txt）。"""
import json

from . import net

NAME = 'minimax'
KEY_FILE = 'minimax.txt'
DEFAULT_MODEL = 'speech-2.8-hd'
MAX_TEXT = 10000           # 官方文档：单次文本少于一万字符
BASE = 'https://api.minimax.io'
RETRY_STATUS = (1002, 1039)   # 限流类，可以等一会再试


def _base():
    return net.base_url('CREATOR_VOICE_MINIMAX_BASE', BASE)


def _head(key):
    return {'Authorization': f'Bearer {key}', 'Content-Type': 'application/json', 'User-Agent': 'creator-voice-plugin'}


def estimate(text):
    """开跑前保守估算：汉字等非 ASCII 字符按 2 计（MiniMax 的计费口径拿不准，宁可估多）。实际用量以服务商回的为准。"""
    return sum(2 if ord(c) > 127 else 1 for c in text)


def _answer(raw):
    data = json.loads(raw)
    resp = data.get('base_resp') or {}
    code = resp.get('status_code', 0)
    if code:
        if code == 1004:
            raise net.Bad('MiniMax 不认这个密钥（1004）。请用户检查 插件密钥/minimax.txt。')
        raise net.Fail(f'MiniMax 回了错误 {code}：{resp.get("status_msg", "")}', code in RETRY_STATUS)
    return data


def voices(key, call):
    data = _answer(call(lambda: net.http('POST', f'{_base()}/v1/get_voice', _head(key), json.dumps({'voice_type': 'all'}).encode())))
    kinds = (('system_voice', '系统音色'), ('voice_cloning', '克隆音色'), ('voice_generation', '生成音色'))
    return [dict(id=v['voice_id'], name=v.get('voice_name') or v.get('description') or '', kind=label)
            for field, label in kinds for v in data.get(field) or []]


def quota(key, call):
    raise net.Bad('MiniMax 没有公开的剩余额度查询接口，请用户在 MiniMax 控制台看余额。合成时回话里会写这次实际用了多少字符。')


def synth(key, call, voice, text, model):
    if len(text) >= MAX_TEXT:
        raise net.Bad(f'这一句有 {len(text)} 个字符，超过 MiniMax 单次上限 {MAX_TEXT}，请先把文稿拆短。')
    body = json.dumps({'model': model or DEFAULT_MODEL, 'text': text, 'stream': False, 'output_format': 'hex',
                       'voice_setting': {'voice_id': voice}, 'audio_setting': {'sample_rate': 32000, 'format': 'mp3'}}).encode('utf-8')

    def action():
        return _answer(net.http('POST', f'{_base()}/v1/t2a_v2', _head(key), body, paid=True))
    data = call(action)
    try:
        audio = bytes.fromhex((data.get('data') or {}).get('audio') or '')
    except ValueError:
        audio = b''
    if not audio:
        raise net.Bad('MiniMax 回了空的声音。')
    used = (data.get('extra_info') or {}).get('usage_characters')
    if isinstance(used, float) and used == used and 0 <= used < 1e15:   # 12.0 这样的照收
        used = int(used)
    if not isinstance(used, int) or isinstance(used, bool) or used < 0:   # 声音已经出了、钱已经花了：用量读不懂也不能丢掉这一句，按估算记
        used = estimate(text)
    return audio, 'mp3', used
