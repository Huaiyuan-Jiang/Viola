"""ElevenLabs 配音（官方 HTTP 接口，Key 放 插件密钥/elevenlabs.txt）。每个服务商一个这样的文件：NAME、KEY_FILE、DEFAULT_MODEL、
MAX_TEXT、estimate、voices、quota、synth。"""
import json
from urllib.parse import quote, urlencode

from . import net

NAME = 'elevenlabs'
KEY_FILE = 'elevenlabs.txt'
DEFAULT_MODEL = 'eleven_multilingual_v2'
MAX_TEXT = None            # 单句上限由服务商按模型定，超了它会回错
BASE = 'https://api.elevenlabs.io'


def _base():
    return net.base_url('CREATOR_VOICE_ELEVENLABS_BASE', BASE)


def _head(key, **more):
    return {'xi-api-key': key, 'User-Agent': 'creator-voice-plugin', **more}


def estimate(text):
    """这句要用多少字符（ElevenLabs 按字符数算）。"""
    return len(text)


def voices(key, call):
    """账号里能用的音色：[{id, name, kind}]。"""
    found, token = [], ''
    for _ in range(20):
        query = {'page_size': 100, **({'next_page_token': token} if token else {})}
        data = json.loads(call(lambda q=query: net.http('GET', f'{_base()}/v2/voices?{urlencode(q)}', _head(key))))
        found += [dict(id=v['voice_id'], name=v.get('name', ''), kind=v.get('category', '')) for v in data.get('voices', [])]
        token = data.get('next_page_token') or ''
        if not (data.get('has_more') and token):
            break
    return found


def quota(key, call):
    """(已用, 上限)，单位字符。"""
    data = json.loads(call(lambda: net.http('GET', f'{_base()}/v1/user/subscription', _head(key))))
    return int(data['character_count']), int(data['character_limit'])


def synth(key, call, voice, text, model):
    """合成一句。回 (音频字节, 扩展名, 实际用的字符数)。"""
    body = json.dumps({'text': text, 'model_id': model or DEFAULT_MODEL}).encode('utf-8')
    url = f'{_base()}/v1/text-to-speech/{quote(voice, safe="")}?output_format=mp3_44100_128'
    audio = call(lambda: net.http('POST', url, _head(key, **{'Content-Type': 'application/json', 'Accept': 'audio/mpeg'}), body, paid=True))
    if not audio:
        raise net.Bad('ElevenLabs 回了空的声音。')
    return audio, 'mp3', len(text)
