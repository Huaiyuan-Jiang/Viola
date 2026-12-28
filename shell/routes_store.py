"""User-owned subscription settings. The JSON file contains route metadata only."""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import uuid
from urllib.parse import urlsplit

from core.bases.base import user_dir
from core.events import claim, let_go
from tools.key_helper import SAFE_ID, Vault
from tools import relay_check
from tools.routes_loader import MODEL, https_url, load_presets, read, require, user_url

NAME = '线路.json'
SUPPORTED = ('claude_route', 'opencode', 'dsh', 'mcode', 'codebuddy')   # every program a key can run on
SETTINGS_PAGE = ('claude_route',)   # what the settings page adds for a preset; rows on the other programs come from the first-run guide (tools/onboard.py)
CUSTOM = 'custom'
ROW_FIELDS = {'id', 'name', 'preset_id', 'harness', 'base_url', 'model', 'enabled', 'metered_approved', 'endpoint', 'protocol', 'checked'}
INPUT_FIELDS = ROW_FIELDS - {'id', 'metered_approved', 'endpoint', 'checked'}   # checked: what the last try of a custom row said (tools/relay_check.py), '' before any
# A custom subscription speaks one of these to its vendor; the program it runs on is the software's choice, never the user's:
# one already on this computer that speaks it, else the first the software can install by itself (shell/onboard_install.py).
PROTOCOLS = ('openai-chat', 'anthropic', 'openai-responses')   # openai-responses: a relay that answers only OpenAI's Responses API
PREFER = {'openai-chat': ('opencode', 'dsh', 'mcode'), 'anthropic': ('claude_route', 'opencode', 'dsh', 'mcode'),
          'openai-responses': ('opencode',)}   # any that is already here first, in this order; Responses: OpenAI's own package in OpenCode, tried on its 1.19.6
PROGRAM = dict(claude_route='claude', opencode='opencode', dsh='dsh', mcode='mcode', codebuddy='codebuddy')   # harness -> program id
INSTALLABLE = ('opencode', 'codebuddy', 'dsh', 'mcode')   # what shell/onboard_install.py installs
CHECKED = ('', *relay_check.WHY)
TITLES = dict(claude='Claude Code', opencode='OpenCode', dsh='DeepSeek Harness', mcode='MiniMax Code', codebuddy='CodeBuddy Code')


def installed(program):
    """Is this program on this computer (shell/onboard_programs.py locate: the user's path, PATH, its official place, ours)?"""
    try:
        from shell import onboard_programs
        return onboard_programs.locate(program) is not None
    except (ImportError, KeyError, OSError):
        return False


def guess_protocol(base_url, model):
    """What an old custom row without the field most likely speaks: Anthropic only when the address or the model says so."""
    return 'anthropic' if 'anthropic' in str(base_url).lower() or str(model).lower().startswith('claude') else 'openai-chat'


def choose_program(protocol, current=None):
    """The harness a custom row runs on: the current one when it speaks the protocol and is here, else the first that is here, else the
    first the software installs itself."""
    options = PREFER[protocol]
    here = [h for h in options if installed(PROGRAM[h])]
    if current in here:
        return current
    return here[0] if here else next(h for h in options if PROGRAM[h] in INSTALLABLE)


class RouteStore:
    def __init__(self, folder=None, *, vault=None, presets=None, checker=None):
        self.folder = Path(folder or user_dir()).resolve()
        self.path = self.folder / NAME
        scope = hashlib.sha256(os.path.normcase(str(self.folder)).encode('utf-8')).hexdigest()[:32]
        self.vault = vault if vault is not None else Vault(scope)
        self.presets = presets if presets is not None else load_presets()
        self.checker = checker or relay_check.probe   # how a custom row is tried before it is switched on (tests: a stand-in)

    @contextmanager
    def locked(self):
        deadline = time.monotonic() + 3
        while (lock := claim(self.folder / '.routes.lock')) is None:
            if time.monotonic() >= deadline:
                raise OSError('订阅正在保存。')
            time.sleep(0.05)
        try:
            yield
        finally:
            let_go(lock)

    def _load_all(self):
        try:
            state = read(self.path)
        except FileNotFoundError:
            return {}, ([], {})
        except (OSError, ValueError, RecursionError):
            raise ValueError('订阅配置读不出来。') from None
        require(isinstance(state, dict) and state.keys() == {'version', 'routes'} and
                type(state['version']) is int and state['version'] == 1 and isinstance(state['routes'], list))
        rows, order, kept = {}, [], {}
        for raw in state['routes']:
            require(isinstance(raw, dict))
            row = dict(raw)
            if 'protocol' not in row:   # a row from an older version
                row['protocol'] = guess_protocol(row.get('base_url'), row.get('model')) if row.get('preset_id') == CUSTOM else ''
            row.setdefault('checked', '')
            require(row['checked'] in CHECKED)
            require(row.keys() == ROW_FIELDS)
            self._id(row['id'])
            require(row['id'] not in rows and row['id'] not in kept and type(row['metered_approved']) is bool)
            require(isinstance(row['preset_id'], str) and row['preset_id'] and isinstance(row['harness'], str) and row['harness'])
            # Retired preset or harness from an older version: keep verbatim on disk for rollback, hide from UI and runtime.
            if (row['preset_id'] != CUSTOM and row['preset_id'] not in self.presets) or row['harness'] not in SUPPORTED:
                kept[row['id']] = raw
                order.append(row['id'])
                continue
            require(self._fields({k: row[k] for k in INPUT_FIELDS}, choose=False) == {k: row[k] for k in INPUT_FIELDS})
            require(user_url(row['endpoint']) == row['endpoint'])
            rows[row['id']] = row
            order.append(row['id'])
        return rows, (order, kept)

    def _load(self):
        return self._load_all()[0]

    def _write(self, rows, preserved=None):
        if preserved:
            order, kept = preserved
            merged = [rows[rid] if rid in rows else kept[rid] for rid in order if rid in rows or rid in kept]
            seen = set(order)
            merged.extend(row for rid, row in rows.items() if rid not in seen)
        else:
            merged = list(rows.values())
        fd, temp = tempfile.mkstemp(dir=self.folder, prefix='.routes-', suffix='.tmp')
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as stream:
                json.dump({'version': 1, 'routes': merged}, stream, ensure_ascii=False, indent=2)
                stream.write('\n')
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp, self.path)
        finally:
            Path(temp).unlink(missing_ok=True)

    @staticmethod
    def _id(route_id):
        require(isinstance(route_id, str) and SAFE_ID.fullmatch(route_id), '找不到这条订阅。')

    def _get(self, rows, route_id):
        self._id(route_id)
        require(route_id in rows, '找不到这条订阅。')
        return rows[route_id]

    def _fields(self, data, choose=True):
        require(isinstance(data, dict) and data.keys() <= INPUT_FIELDS)
        pid = data.get('preset_id')
        require(isinstance(pid, str) and (pid in self.presets or pid == CUSTOM), '请选择订阅。')
        preset = self.presets.get(pid)
        harness = data.get('harness', SUPPORTED[0])
        require(harness in SUPPORTED or (preset is None and harness == 'auto'), '这个 AI 程序暂时不能用于订阅。')
        protocol = data.get('protocol') or ''
        if preset is None:   # custom: what it speaks, and a program that speaks it (the settings page always sent Claude Code)
            protocol = protocol or guess_protocol(data.get('base_url', ''), data.get('model', ''))
            require(protocol in PROTOCOLS, '请选这家服务的接口是 OpenAI 兼容还是 Anthropic 兼容。')
            harness = choose_program(protocol, harness) if choose or harness not in SUPPORTED else harness   # a stored row keeps its own
        else:
            protocol = ''
        name = data.get('name', preset['title'] if preset else '自定义订阅')
        require(isinstance(name, str) and 0 < len(name.strip()) <= 80 and name.isprintable(), '请填写订阅名称。')
        model = data.get('model', preset['models'][0]['id'] if preset else '')
        require(isinstance(model, str) and MODEL.fullmatch(model), '请填写可用模型的名称。')
        base_url = data.get('base_url', '')
        require(isinstance(base_url, str))
        base_url = user_url(base_url) if base_url else ''
        if preset:
            channel = self._channel(preset, harness)
            if base_url == https_url(channel['base_url']):
                base_url = ''
        require(preset is not None or base_url, '请填写服务地址。')
        enabled = data.get('enabled', False)
        require(type(enabled) is bool)
        return dict(name=name.strip(), preset_id=pid, harness=harness,
                    base_url=base_url, model=model, enabled=enabled, protocol=protocol)

    @staticmethod
    def _channel(preset, harness):
        channel = next((c for c in preset['channels'] if c['harness'] == harness), None)
        require(channel is not None, '这个订阅不支持所选的 AI 程序。')
        return channel

    def _destination(self, row):
        preset = self.presets.get(row['preset_id'])
        if row['base_url']:   # the line a custom row runs on, as a preset would describe it, so every program reads it the same way;
            # a preset's row at an address of the user's keeps the preset's line for that program, only the address changes (it had no protocol)
            line = dict(harness=row['harness'], protocol=row.get('protocol') or 'openai-chat', base_url=self._program_url(row), auth='bearer', env={}) if preset is None \
                else self._moved(self._channel(preset, row['harness']), row)
            return row['base_url'], 'metered', line
        channel = self._channel(preset, row['harness'])
        return https_url(channel['base_url']), preset['billing'], channel

    def _key(self, row, key):
        key = Vault.clean(key)
        preset = self.presets.get(row['preset_id']) or {}
        prefixes = preset.get('key_prefixes', []) if not row['base_url'] else []
        require(not prefixes or key.startswith(tuple(prefixes)), '这个套餐要用它专用的 API Key，普通的 API Key 用不了。')
        require(not any(key in row[f] for f in ('name', 'endpoint', 'model')), '请把 API Key 只填在 API Key 那一栏。')
        return key

    @staticmethod
    def _program_url(row):
        """A custom row's address as its program wants it: kept without /v1 for Anthropic (Claude Code adds it), OpenCode's Anthropic
        package wants it with (as the presets' own OpenCode lines have it)."""
        url = row['base_url']
        return url + '/v1' if row.get('protocol') == 'anthropic' and row['harness'] == 'opencode' and not url.endswith('/v1') else url

    def probe(self, data, *, route_id=None, key=None, list_only=False):
        """Try a custom subscription before it is kept (tools/relay_check.py): the way it talks, its models, one very short message. The key
        given, else the one kept for that row. What comes back never holds the key."""
        require(isinstance(data, dict) and data.keys() <= INPUT_FIELDS)
        if key is None:
            row = self._get(self._load(), route_id)
            require(self._kept_for(row, data.get('base_url', '')), '请先清除原来的 API Key，再改服务地址或服务商。')
            require(self.vault.exists(self._slot(row)), '请先填 API Key。')
            key = self.vault.read(self._slot(row))
        key = Vault.clean(key)
        chosen = data.get('protocol') if data.get('protocol') in PROTOCOLS else ''
        return self.checker(data.get('base_url', ''), key, data.get('model', ''), chosen, **({'list_only': True} if list_only else {}))   # list_only：只列模型、一句话不发

    @staticmethod
    def _kept_for(row, url):
        """A kept key goes only to the address it was kept for (its vault slot is the row and that address); any other needs a key typed for it."""
        try:
            return relay_check.address(url) == relay_check.address(row['endpoint'])
        except ValueError:
            return False

    def at_vendor(self, preset_id, harness, endpoint):
        """Is this a vendor's row on the vendor's own address? Only then is its key the vendor's, to be asked of the vendor's other
        addresses or given to another of its rows; a row the user moved to an address of theirs keeps its key there."""
        preset = self.presets.get(preset_id) or {}
        channel = next((c for c in preset.get('channels', []) if c['harness'] == harness), None)
        return channel is not None and endpoint == https_url(channel['base_url'])

    def saved(self):
        """Every row as it is kept, with has_key. Only looks: no program is looked for, nothing is moved or written."""
        return [dict(row, has_key=self.vault.exists(self._slot(row))) for row in self._load().values()]

    def empty(self):
        """Is no row kept here at all, one of an older version included?"""
        return not self._load_all()[1][0]

    def vendor_key(self, preset_id):
        """The key kept for this vendor on its own address, or None. Only looks: no other row is read, no program is looked for, nothing is moved or written."""
        for row in self._load().values():
            if row['preset_id'] == preset_id and row['endpoint'] == self._destination(row)[0] and self.at_vendor(preset_id, row['harness'], row['endpoint']) and self.vault.exists(self._slot(row)):
                return self.vault.read(self._slot(row))
        return None

    @staticmethod
    def _moved(channel, row):
        """A preset's line at an address of the user's: the vendor's own protocol while the address is still the vendor's (same domain),
        else what the address and the model say."""
        domain = lambda url: '.'.join((urlsplit(url).hostname or '').split('.')[-2:])  # noqa: E731
        same = domain(row['base_url']) == domain(channel['base_url'])
        return dict(channel, base_url=row['base_url'], protocol=channel['protocol'] if same else (row.get('protocol') or guess_protocol(row['base_url'], row['model'])))

    def _public(self, row):
        address, billing, _ = self._destination(row)
        current = row['endpoint'] == address
        has_key = current and self.vault.exists(self._slot(row))
        program = PROGRAM.get(row['harness'], row['harness'])
        ready = installed(program)
        failed = row['checked'] not in ('', 'ok', 'busy')
        blocked = ('' if ready else f'要用 {TITLES.get(program, program)} 来跑这条订阅，这台电脑上还没有，' +
                   ('软件正在替你装，装好就能用。' if program in INSTALLABLE else '请先装好它。')) or \
                  ('' if has_key else '还没有存 API Key，点「换 API Key」填上。') or \
                  (relay_check.WHY[row['checked']] if failed else '') or \
                  ('' if row['enabled'] else '还没启用，打开「启用」就能用。') or \
                  ('' if billing != 'metered' or row['metered_approved'] else '这条是按量付费，点「确认按量使用」以后才会用。')
        install = program if not ready and program in INSTALLABLE else None
        fix = (dict(kind='install', program=install, title=TITLES.get(program, program)) if install else dict(kind='program', title=TITLES.get(program, program)) if not ready
               else dict(kind='key') if not has_key else dict(kind='check', code=row['checked']) if failed else dict(kind='enable') if not row['enabled']
               else dict(kind='metered') if blocked else None)
        return {**row, 'endpoint': address, 'billing': billing, 'has_key': has_key,
                'enabled': current and row['enabled'], 'needs_rebind': not current,
                'selector': f"{row['id']}/{row['model']}", 'program': program, 'program_title': TITLES.get(program, program),
                'program_ready': ready, 'install': install, 'blocked': blocked,
                'usable': not blocked, 'why': blocked, 'fix': fix}   # the settings row: why it cannot run yet and what fixes it, in the window's names

    @staticmethod
    def _slot(row):
        binding = row['id'] + ':' + row['endpoint']
        return hashlib.sha256(binding.encode('utf-8')).hexdigest()

    def presets_for_ui(self):
        return [dict(id=p['id'], title=p['title'], billing=p['billing'], key_page=p['key_page'], models=p['models'],
                     channels=[dict(harness=c['harness'], base_url=c['base_url']) for c in p['channels'] if c['harness'] in SETTINGS_PAGE])
                for p in self.presets.values()]

    def list(self):
        rows = self._load()
        moved = {k: choose_program(r['protocol'], r['harness']) for k, r in rows.items() if r['preset_id'] == CUSTOM and r['protocol'] in PROTOCOLS}
        if any(rows[k]['harness'] != h for k, h in moved.items()):
            with self.locked():
                rows, preserved = self._load_all()
                for k, h in moved.items():
                    if k in rows and rows[k]['harness'] != h:
                        rows[k]['harness'] = h   # the endpoint and the key stay: the vault slot is the row and its address, not the program
                self._write(rows, preserved)
        return [self._public(row) for row in rows.values()]

    def get(self, route_id):
        return self._public(self._get(self._load(), route_id))

    def validate(self, data):
        row = self._fields(data)
        endpoint, billing, _ = self._destination(row)
        return dict(endpoint=endpoint, billing=billing, model=row['model'])

    def save(self, data, *, route_id=None, key=None, approve_metered=None):
        tried = self._ask(data, route_id, key)   # before the lock: it may wait on the network
        with self.locked():
            rows, preserved = self._load_all()
            old = self._get(rows, route_id) if route_id is not None else None
            row = self._fields(data)
            route_id = old['id'] if old else uuid.uuid4().hex
            row['id'] = route_id
            row['checked'] = old['checked'] if old and (old['base_url'], old['model'], old['protocol']) == (row['base_url'], row['model'], row['protocol']) and key is None else ''
            if tried is not None and tried['code'] != 'unchecked':
                self._adopt(row, old, tried)
            destination = self._destination(row)
            row['endpoint'] = destination[0]
            same = old is not None and old['endpoint'] == row['endpoint'] and old['preset_id'] == row['preset_id']
            has_key = old is not None and self.vault.exists(self._slot(old))
            require(not has_key or same, '请先清除原来的 API Key，再改服务地址或服务商。')
            require(key is None or old is None, '请用「换 API Key」保存新的 API Key。')
            require(approve_metered is None or type(approve_metered) is bool)
            approval = bool(same and old['metered_approved']) if approve_metered is None else approve_metered
            row['metered_approved'] = destination[1] == 'metered' and approval
            if row['enabled']:
                require(has_key or key is not None, '请先保存 API Key。')
                require(destination[1] != 'metered' or row['metered_approved'], '请先确认按量使用。')
            if key is not None:
                self.vault.save(self._slot(row), self._key(row, key))
            rows[route_id] = row
            if tried is not None and tried['code'] != 'unchecked':
                row['checked'] = tried['code'] if tried['code'] in CHECKED else 'not-api'
                row['enabled'] = row['enabled'] and tried['ok']   # 已启用 only once it answered
            try:
                self._write(rows, preserved)
            except OSError:
                if key is not None:
                    self.vault.delete(self._slot(row))
                raise
            return dict(self._public(row), **({'check': {k: tried[k] for k in ('ok', 'code', 'why', 'models', 'protocol')}} if tried else {}))

    def _ask(self, data, route_id, key):
        """A custom row about to be switched on is tried first: when it is new, has a new key or address or model, or was never tried.
        None when there is nothing to try."""
        try:
            rows = self._load()
            old = self._get(rows, route_id) if route_id is not None else None
            row = self._fields(data)
        except ValueError:
            return None   # save says what is wrong
        if row['preset_id'] != CUSTOM or not row['enabled']:
            return None
        changed = not old or (old['base_url'], old['model'], old['protocol']) != (row['base_url'], row['model'], row['protocol']) or key is not None or old['checked'] == ''   # protocol: a different wire format needs a fresh check
        if not changed:
            return None
        if key is None:
            if not (old and old['preset_id'] == row['preset_id'] and self._kept_for(old, row['base_url']) and self.vault.exists(self._slot(old))):
                return None   # another address or vendor: save asks for a key typed for it, nothing is sent
            key = self.vault.read(self._slot(old))
        return self.checker(row['base_url'], Vault.clean(key), row['model'], data.get('protocol') if data.get('protocol') in PROTOCOLS else '')

    def relearn(self, route_id, protocol, endpoint):
        """A custom row whose relay answered, at work, that it takes only another way of talking (only Responses): that way kept
        for it when the same program speaks it and one very short message that way, at the address the program will ask, is answered.
        True when kept (or another seat kept it already), so the turn can simply be sent again; None when it was not answered, or the row
        is no longer the one the turn ran on (nothing written, the key sent nowhere); False when only the user can change it."""
        require(protocol in PROTOCOLS)
        with self.locked():
            row = self._get(self._load(), route_id)
            if row['preset_id'] != CUSTOM or choose_program(protocol, row['harness']) != row['harness']:
                return False   # another program would run it: the user's to change (the seat is bound to the program), nothing written
            if row['protocol'] == protocol:
                return True
            if not self._usable(row, endpoint):
                return None
            key = Vault.clean(self.vault.read(self._slot(row)) or '')
        if not key or (os.environ.get('CREATOR_FAKE_ONLY') == '1' and not relay_check.nearby(row['base_url'])):
            return None
        if relay_check.said(protocol, row['base_url'], key, 'bearer', row['model']) != 'ok':   # once, on that way only
            return None
        with self.locked():
            rows, preserved = self._load_all()
            now = self._get(rows, route_id)
            if any(now[k] != row[k] for k in ROW_FIELDS) or not self._usable(now, endpoint):
                return None   # changed while it was tried: what the user saved stands
            now['protocol'] = protocol
            self._write(rows, preserved)   # the endpoint and the key stay: the vault slot is the row and its address
            return True

    def _usable(self, row, endpoint):
        """The row as a turn may run on it (resolve): on, approved when metered, its key bound to the address it is sent to."""
        where, billing, _ = self._destination(row)
        return (row['enabled'] and (billing != 'metered' or row['metered_approved']) and where == row['endpoint'] == row['base_url'] == endpoint
                and self.vault.exists(self._slot(row)))

    def _adopt(self, row, old, tried):
        """What the try found: the way it talks, the program for that, and where the program knocks when no kept key is bound to the
        address yet (a kept key stays with the address it was kept for)."""
        if tried.get('protocol') in PROTOCOLS and tried['code'] in ('ok', 'busy', 'bad-model', 'pick-model', 'no-balance'):
            row['protocol'] = tried['protocol']
            row['harness'] = choose_program(row['protocol'], row['harness'])
            if tried.get('base_url') and (old is None or not self.vault.exists(self._slot(old))):
                row['base_url'] = user_url(tried['base_url'])   # derived from the address as checked (https)
            row['endpoint'] = self._destination(row)[0]

    def set_key(self, route_id, key, *, endpoint, tried=None):
        with self.locked():
            rows, preserved = self._load_all()
            row = self._get(rows, route_id)
            require(endpoint == row['endpoint'] == self._destination(row)[0], '订阅地址已更改，请重新保存订阅。')
            slot, value, prior = self._slot(row), self._key(row, key), row.copy()
            if tried is not None and tried.get('code') != 'unchecked':   # 新界面「其他」原地换 Key 前刚用它试过：记下结果，编号不变（tools/onboard.py save_custom）
                row['checked'] = tried['code'] if tried['code'] in CHECKED else 'not-api'
                row.update(enabled=bool(tried.get('ok')), metered_approved=self._destination(row)[1] == 'metered')
            elif row['preset_id'] == CUSTOM:
                row.update(checked='', enabled=False)
            else:
                self.vault.save(slot, value)
                return self._public(row)
            # 先撤掉旧验证或记录这次试连。线路写不进去时，凭据库仍是原值。
            self._write(rows, preserved)
            try:
                self.vault.save(slot, value)
            except (OSError, ValueError):
                rows[route_id] = prior
                self._write(rows, preserved)
                raise
            return self._public(row)

    def _disable_and_clear(self, rows, preserved, row):
        # A failed settings write must leave the credential untouched. A failed deletion must leave the route disabled.
        row.update(enabled=False, metered_approved=False)
        self._write(rows, preserved)
        try:
            self.vault.delete(self._slot(row))
        except (ValueError, OSError):
            raise ValueError('订阅已停用，API Key 没清掉，请重试。') from None

    def clear_key(self, route_id):
        with self.locked():
            rows, preserved = self._load_all()
            row = self._get(rows, route_id)
            self._disable_and_clear(rows, preserved, row)
            return self._public(row)

    def remove(self, route_id):
        with self.locked():
            rows, preserved = self._load_all()
            row = self._get(rows, route_id)
            self._disable_and_clear(rows, preserved, row)
            del rows[route_id]
            self._write(rows, preserved)
        return True

    def resolve(self, harness, selector):
        route_id, _, model = str(selector or '').partition('/')
        row = self._get(self._load(), route_id)
        require(row['harness'] == harness and model == row['model'], '订阅的模型已更改，请重新选择。')
        require(row['enabled'], '请先在「订阅接入」启用这个订阅。')
        endpoint, billing, channel = self._destination(row)
        require(billing != 'metered' or row['metered_approved'], '请先在「订阅接入」确认按量使用。')
        require(endpoint == row['endpoint'], '订阅地址已更改，请重新保存订阅。')
        slot = self._slot(row)
        require(self.vault.exists(slot), '请先在「订阅接入」保存 API Key。')
        return dict(id=route_id, slot=slot, preset_id=row['preset_id'], model=model, endpoint=endpoint, billing=billing, channel=channel)


KIND = {'ok': 'ok', 'busy': 'ok', 'pick-model': 'ok', 'need-model': 'ok', 'unchecked': 'ok', 'bad-address': 'address', 'not-api': 'address',
        'offline': 'network', 'bad-key': 'key', 'bad-model': 'model', 'no-balance': 'quota', 'wrong-protocol': 'protocol', 'unreachable': 'unknown'}


def for_page(tried):
    """A try as shell/ui/custom-route.js reads it: {ok, protocol, models, result: {kind, text}}; its own line says the kind, text only adds
    what that line does not (the /v1 hint, the busy note)."""
    kind = KIND.get(tried['code'], 'unknown')
    text = tried['why'] if tried['code'] in ('not-api', 'busy') else ''
    return dict(ok=tried['ok'], code=tried['code'], protocol=tried['protocol'], models=tried['models'], result=dict(kind=kind, text=text))


def dispatch(store, op, p):
    fields = {
        'list': set(), 'presets': set(), 'validate': {'data'}, 'save': {'data', 'id', 'key', 'approve_metered'},
        'set-key': {'id', 'key', 'endpoint'}, 'clear-key': {'id'}, 'remove': {'id'}, 'probe': {'data', 'id', 'key', 'endpoint'},
        'try': {'endpoint', 'key', 'protocol', 'model'},
    }
    require(op in fields and isinstance(p, dict) and p.keys() <= fields[op], '不认识这项订阅操作。')
    if op == 'list':
        return store.list()
    if op == 'presets':
        return store.presets_for_ui()
    if op == 'validate':
        return store.validate(p.get('data'))
    if op == 'save':
        return store.save(p.get('data'), route_id=p.get('id'), key=p.get('key'), approve_metered=p.get('approve_metered'))
    if op == 'set-key':
        return store.set_key(p.get('id'), p.get('key'), endpoint=p.get('endpoint'))
    if op == 'probe' and 'endpoint' in p:   # the page's custom-route form (shell/ui/custom-route.js): {endpoint, key}
        return for_page(store.probe(dict(base_url=p.get('endpoint')), key=p.get('key'), list_only=True))
    if op == 'probe':
        return store.probe(p.get('data'), route_id=p.get('id'), key=p.get('key'), list_only=True)
    if op == 'try':   # the same form: one very short message on the way the user picked, before save
        return for_page(store.probe(dict(base_url=p.get('endpoint'), model=p.get('model') or '', protocol=p.get('protocol') or ''), key=p.get('key')))
    if op == 'clear-key':
        return store.clear_key(p.get('id'))
    return store.remove(p.get('id'))


def main():
    # This process reports only errors with fixed text and public fields.
    try:
        request = json.loads(sys.stdin.read(24_577))
        if not isinstance(request, dict) or not isinstance(request.get('op'), str):
            raise TypeError
        result = {'ok': True, 'value': dispatch(RouteStore(), request['op'], request.get('payload', {}))}
    except (TypeError, KeyError, RecursionError):
        result = {'ok': False, 'error': '订阅操作有误。'}
    except (json.JSONDecodeError, UnicodeError):
        result = {'ok': False, 'error': '订阅设置读不出来。'}
    except ValueError as error:
        result = {'ok': False, 'error': str(error)}
    except OSError:
        result = {'ok': False, 'error': '订阅改动没能保存或读取。请稍后再试。'}
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    main()
