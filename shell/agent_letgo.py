"""The window wants a project whose lock another process holds. When that is the background service other AI programs drive the
software through (headless/agent_host.py 接入后台), ask it to let go: idle, it just closes the project; with work going, the work is
stopped there and the window carries it on (the service gives the words to say, `carry_on`). Standard library only, quick to fail:
no service, or one that does not answer, is the old case (another window holds it).

Its state file sits in the window's own folder (shell/main.cjs userData; CREATOR_USER_DATA in checks), the same place
headless/agent_host.py state_path writes it."""
import json
import os
import re
import urllib.error
import urllib.request
from pathlib import Path

STATE = '接入后台.json'
WAIT = 80.0   # longer than the service may take: stopping the work there (agent_host.HANDOVER_WAIT 30) and closing (engine.CLOSE_WAIT 30)
_URL = re.compile(r'^http://127\.0\.0\.1:([1-9]\d{0,4})$')


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def window_dir():
    import sys
    if os.environ.get('CREATOR_USER_DATA'):
        return Path(os.environ['CREATOR_USER_DATA'])
    old = Path(os.environ.get('APPDATA') or (Path.home() / 'Library' / 'Application Support' if sys.platform == 'darwin' else os.environ.get('XDG_CONFIG_HOME') or Path.home() / '.config')) / 'creator-shell'
    if os.name == 'nt':
        mine = Path(os.environ['LOCALAPPDATA']) / '小薇' / '窗口' if os.environ.get('LOCALAPPDATA') else old
    elif sys.platform == 'darwin':
        mine = Path(os.environ.get('LOCALAPPDATA') or Path.home() / 'Library' / 'Application Support') / '小薇' / '窗口'
    else:
        mine = Path(os.environ.get('LOCALAPPDATA') or os.environ.get('XDG_DATA_HOME') or Path.home() / '.local' / 'share') / '小薇' / '窗口'
    return old if old.is_dir() and not mine.is_dir() else mine   # shell/userdata.cjs place()


def let_go(folder, take=True):
    """The service's answer ({released, busy, who, carry_on}), or None when no service holds anything here."""
    try:
        got = json.loads((window_dir() / STATE).read_text(encoding='utf-8'))
        url, token = got['base_url'], got['token']
    except (OSError, ValueError, KeyError, TypeError):
        return None
    port = _URL.match(url) if isinstance(url, str) else None
    if not port or int(port.group(1)) > 65535 or not isinstance(token, str):
        return None
    req = urllib.request.Request(url + '/v1/agent/let-go', data=json.dumps(dict(folder=str(folder), take=take)).encode('utf-8'), method='POST',
                                 headers={'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json'})
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect).open(req, timeout=WAIT) as resp:
            out = json.loads(resp.read().decode('utf-8') or '{}')
    except (urllib.error.URLError, OSError, ValueError):
        return None
    return out if isinstance(out, dict) else None
