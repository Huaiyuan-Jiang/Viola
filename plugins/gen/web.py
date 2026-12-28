"""The two HTTP ways: OpenAI's image API (and services copying its format) and Gemini's Interactions API.

Both answer in one request, so there is nothing to poll. The key is read from the environment variable the service description
names, at the moment of sending, and goes nowhere else: not into a job, a quote, a record, or any text. Redirects are not
followed, so the key header is never carried to another address. Request shapes follow the official pages (OpenAI image generation guide; Google AI Studio image generation page); neither has been run against the real service.
"""
import base64
import http.client
import json
import mimetypes
import os
import urllib.error
import urllib.request
import uuid

from . import store

HTTP = {'openai-images', 'gemini'}
BROKEN = (OSError, ValueError, http.client.HTTPException)   # what a request or download cut off on the way can raise
SUFFIX = {'image/png': '.png', 'image/jpeg': '.jpg', 'image/webp': '.webp'}


class Answered(Exception):
    """The service answered with an error status. Whether it made (and charged for) anything is not known from the status alone."""


class Stay(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None   # a redirect becomes an error answer instead of a second request carrying the key


OPEN = urllib.request.build_opener(Stay)


def key(desc):
    return next((os.environ[k] for k in desc['http']['key_env'] if os.environ.get(k)), '')


def base(desc):
    return (os.environ.get(desc['http'].get('base_env') or '') or desc['http']['base']).rstrip('/')


def hide(desc, text):
    """Text with any key this service could use, and anything shaped like a secret, blanked out."""
    return store.scrub(text, [os.environ.get(name, '') for name in desc['http']['key_env']])


def headers(desc):
    secret = key(desc)
    if desc['protocol'] == 'gemini':
        return {'x-goog-api-key': secret, 'Api-Revision': desc['http'].get('revision', '2026-05-20')}
    return {'Authorization': f'Bearer {secret}'}


def _json_parts(value):
    # Keep inline image data as views of the approved bytes until HTTP asks for it.
    if isinstance(value, bytes):
        yield b'"'
        yield memoryview(value)
        yield b'"'
    elif isinstance(value, (list, dict)):
        obj = isinstance(value, dict)
        yield b'{' if obj else b'['
        for i, item in enumerate(value):
            if i:
                yield b', '
            if obj:
                yield json.dumps(item, ensure_ascii=False).encode() + b': '
                item = value[item]
            yield from _json_parts(item)
        yield b'}' if obj else b']'
    else:
        yield json.dumps(value, ensure_ascii=False).encode()


def _upload(parts, head):
    head['Content-Length'] = str(sum(4 * ((len(p) + 2) // 3) if isinstance(p, memoryview) else len(p) for p in parts))
    return _chunks(parts)


def _chunks(parts):
    for p in parts:
        if isinstance(p, memoryview):
            # Only the final block may have Base64 padding.
            step = 48 * 1024
            for i in range(0, len(p), step):
                yield base64.b64encode(p[i:i + step])
        else:
            yield p


def ask(desc, path, body=None, form=None, timeout=60):
    """One request; the decoded JSON answer. An error status raises Answered with the service's words (key blanked)."""
    head = headers(desc)
    data = None
    if form is not None:
        boundary = uuid.uuid4().hex
        parts = []
        for name, value in form:
            if isinstance(value, tuple):   # (file name, bytes already read and checked): uploaded as they are, the disk not read again
                filename, raw = value
                kind = mimetypes.guess_type(filename)[0] or 'application/octet-stream'
                filename = filename.replace('"', '_').replace('\r', '_').replace('\n', '_')
                parts.extend((f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"; filename="{filename}"\r\n'
                             f'Content-Type: {kind}\r\n\r\n'.encode('utf-8'), raw, b'\r\n'))
            else:
                parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode('utf-8'))
        parts.append(f'--{boundary}--\r\n'.encode('utf-8'))
        data = _upload(parts, head)
        head['Content-Type'] = f'multipart/form-data; boundary={boundary}'
    elif body is not None:
        data = _upload(list(_json_parts(body)), head) if path == '/interactions' else json.dumps(body, ensure_ascii=False).encode('utf-8')
        head['Content-Type'] = 'application/json'
    request = urllib.request.Request(base(desc) + path, data=data, headers=head, method='POST' if data is not None else 'GET')
    try:
        with OPEN.open(request, timeout=timeout) as answer:
            return json.loads(answer.read().decode('utf-8'))
    except urllib.error.HTTPError as error:
        raise Answered(hide(desc, f'HTTP {error.code} ' + error.read().decode('utf-8', 'replace')[:600]))


def models(desc):
    """Model names that look like image models, from the service's free model list."""
    got = ask(desc, '/models')
    rows = got if isinstance(got, list) else (got.get('data') or got.get('models') or []) if isinstance(got, dict) else []
    names = [r.get('id') or str(r.get('name', '')).split('/')[-1] for r in rows if isinstance(r, dict)]
    return [n for n in names if isinstance(n, str) and 'image' in n.lower()]


def pictures(found):
    """Every image in an answer, wherever it sits: [(bytes, suffix)] for inline base64, [(address, None)] for an image given as a URL."""
    out = []
    if isinstance(found, dict):
        data = found.get('b64_json') or (found.get('data') if found.get('type') in ('image', 'output_image') else None)
        if isinstance(data, str):
            kind = found.get('mime_type') or found.get('mimeType') or 'image/png'
            out.append((base64.b64decode(data), SUFFIX.get(kind, '.png')))
        elif isinstance(found.get('url'), str) and found['url'].startswith(('http://', 'https://')):
            out.append((found['url'], None))
        else:
            for value in found.values():
                out += pictures(value)
    elif isinstance(found, list):
        for value in found:
            out += pictures(value)
    return out


def value(text):
    """A --set value as the JSON body wants it: true/false, a number, or the text itself."""
    if text in ('true', 'false'):
        return text == 'true'
    try:
        return json.loads(text) if text.lstrip('-').replace('.', '', 1).isdigit() else text
    except ValueError:
        return text


def make(desc, job, timeout=600, trusted_refs=()):
    """Send one job and return its pictures. Answered: an error status. OSError or TimeoutError: sent, outcome unknown.
    `trusted_refs`: the reference files as [(name, bytes)], read once from the approved snapshots and checked against their hashes
    by the caller before anything was sent; they are uploaded as they are, the files are not opened again."""
    refs = list(trusted_refs)
    if len(refs) != len(job['refs']):
        raise ValueError('参考图和登记时的不一样多')
    if desc['protocol'] == 'openai-images':
        settings = dict(job['params'], model=job['model'], prompt=job['prompt'], n=1)
        if refs:
            got = ask(desc, '/images/edits', form=[(k, str(v)) for k, v in settings.items()] + [('image[]', r) for r in refs], timeout=timeout)
        else:
            got = ask(desc, '/images/generations', body={k: value(v) if k in job['params'] else v for k, v in settings.items()}, timeout=timeout)
        suffix = '.' + str(job['params'].get('output_format', 'png')).replace('jpeg', 'jpg')
        return [(data, suffix if kind else None) for data, kind in pictures(got.get('data') or [] if isinstance(got, dict) else got)]
    inputs = [dict(type='text', text=job['prompt'])] + [
        dict(type='image', mime_type=mimetypes.guess_type(name)[0] or 'image/png', data=raw) for name, raw in refs]
    got = ask(desc, '/interactions', body=dict(model=job['model'], input=inputs, response_format=dict({k: value(v) for k, v in job['params'].items()}, type='image')), timeout=timeout)
    got = got if isinstance(got, dict) else {}
    if isinstance(got.get('output_image'), dict) and isinstance(got['output_image'].get('data'), str):
        return pictures(dict(got['output_image'], type='image'))
    made = [s for s in got.get('steps') or [] if isinstance(s, dict) and s.get('type') == 'model_output']   # never the input echoed back
    return pictures(made)
