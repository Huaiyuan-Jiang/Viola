"""把小薇装进别家 AI（shell/into_others.py）：只用假的家目录和假的用户目录，起的是假的小薇服务（fake_viola_mcp.py），不花钱。
守的事：每家装、试、卸；装了再卸、中间没人动时文件逐字节回到原样；中间用户自己改了的东西卸掉以后都还在；备份在、不被覆盖；
注释、顺序、BOM、换行符、GBK 编码都不变；读不懂、同名被占、样子特殊的文件不写。"""
import json
import os
import shutil
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from shell import into_others as io  # noqa: E402

FAKE = str(Path(__file__).with_name('fake_viola_mcp.py'))
SPEC = dict(name='xiaowei', command=sys.executable, args=['-B', FAKE], env={'VIOLA_FROM': 'x'}, free='ping')


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='into-others-'))
        self.home = self.tmp / '假 家目录 用户'   # 带空格和中文
        self.user = self.tmp / '小薇用户目录'
        self.home.mkdir()
        self.env = patch.dict(os.environ, {'CREATOR_HOOKUP_HOME': str(self.home), 'CREATOR_USER_DIR': str(self.user),
                                           'CREATOR_HOOKUP_SPEC': json.dumps(SPEC), 'PATH': str(self.tmp / 'nobin')})
        self.env.start()
        self.assertNotEqual(io.home(), Path.home())

    def tearDown(self):
        self.env.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def put(self, rel, data, encoding='utf-8'):
        p = self.home / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data if isinstance(data, bytes) else data.encode(encoding))
        return p

    def run_cmd(self, *argv):
        from io import StringIO
        out = StringIO()
        with patch('sys.stdout', out):
            io.main(list(argv))
        return json.loads(out.getvalue())

    def backups(self, hid):
        d = self.user / io.BACKUPS / hid
        return sorted(d.iterdir()) if d.is_dir() else []

    def roundtrip(self, hid, rel, original, user_edit=None, check=None):
        p = self.put(rel, original)
        r = self.run_cmd('install', hid)
        self.assertTrue(r['ok'], r)
        self.assertTrue(r['results'][0]['tried']['ok'], r)
        installed = p.read_bytes()
        self.assertNotEqual(installed, original)
        if check:
            check(installed)
        self.assertEqual(self.backups(hid)[0].read_bytes(), original)   # 装之前那一份备份
        if user_edit:
            p.write_bytes(user_edit(installed))
        before_uninstall = p.read_bytes()
        r = self.run_cmd('uninstall', hid)
        self.assertTrue(r['ok'], r)
        after = p.read_bytes()
        self.assertEqual(len(self.backups(hid)), 2)
        self.assertEqual(self.backups(hid)[0].read_bytes(), original)
        self.assertEqual(self.backups(hid)[1].read_bytes(), before_uninstall)
        return after


CLAUDE = b'{\n  "numStartups": 3,\n  "mcpServers": {\n    "mine": {\n      "command": "node",\n      "args": ["a.js"]\n    }\n  },\n  "projects": {}\n}'
GEMINI = ('{\r\n    // 我自己的注释\r\n    "theme": "Dark",\r\n    "mcpServers": {\r\n        "fs": { "command": "npx", "args": ["-y", "x"] }, // 行尾注释\r\n'
          '    },\r\n    /* 块注释 */\r\n    "zzz": 1\r\n}\r\n').encode('utf-8')
OPENCODE = b'\xef\xbb\xbf{\n\t"$schema": "https://opencode.ai/config.json",\n\t// keep me\n\t"model": "x/y"\n}\n'
CODEX = 'model = "gpt"\n# 注释留着\n\n[mcp_servers.mine]\ncommand = "node"\nargs = ["a.js"]\n\n[profiles.x]\nmodel = "y"\n'.encode('utf-8')


class EachHost(Base):
    def test_claude_exact_roundtrip(self):
        def check(raw):
            data = json.loads(raw)
            self.assertEqual(list(data), ['numStartups', 'mcpServers', 'projects'])
            self.assertEqual(list(data['mcpServers']), ['mine', 'xiaowei'])
            self.assertEqual(data['mcpServers']['xiaowei'], {'command': sys.executable, 'args': ['-B', FAKE], 'env': {'VIOLA_FROM': 'x'}})
        self.assertEqual(self.roundtrip('claude', '.claude.json', CLAUDE, check=check), CLAUDE)

    def test_gemini_comments_crlf_trailing_comma(self):
        def check(raw):
            text = raw.decode('utf-8')
            self.assertIn('// 我自己的注释', text)
            self.assertNotIn('\n', text.replace('\r\n', ''))   # 只有 CRLF
            self.assertIn('xiaowei', io.parse(text, 'jsonc')['mcpServers'])
        self.assertEqual(self.roundtrip('gemini', '.gemini/settings.json', GEMINI, check=check), GEMINI)

    def test_opencode_bom_tabs_new_key(self):
        def check(raw):
            self.assertTrue(raw.startswith(b'\xef\xbb\xbf'))
            data = io.parse(raw[3:].decode('utf-8'), 'jsonc')
            self.assertEqual(data['mcp']['xiaowei'], {'type': 'local', 'command': [sys.executable, '-B', FAKE], 'enabled': True, 'environment': {'VIOLA_FROM': 'x'}})
            self.assertIn(b'\n\t"mcp"', raw)
        self.assertEqual(self.roundtrip('opencode', '.config/opencode/opencode.jsonc', OPENCODE, check=check), OPENCODE)

    def test_codex_toml(self):
        def check(raw):
            data = tomllib.loads(raw.decode('utf-8'))
            self.assertEqual(data['mcp_servers']['xiaowei']['command'], sys.executable)
            self.assertEqual(data['profiles'], {'x': {'model': 'y'}})
        self.assertEqual(self.roundtrip('codex', '.codex/config.toml', CODEX, check=check), CODEX)

    def test_codex_no_trailing_newline(self):
        orig = b'model = "gpt"'
        self.assertEqual(self.roundtrip('codex', '.codex/config.toml', orig), orig)

    def test_gbk_file_kept_gbk(self):
        orig = '{\n  "theme": "深色",\n  "mcpServers": {}\n}\n'.encode('gb18030')
        def check(raw):
            raw.decode('gb18030')
            self.assertIn('深色'.encode('gb18030'), raw)
        self.assertEqual(self.roundtrip('gemini', '.gemini/settings.json', orig, check=check), orig)

    def test_missing_file_created_then_emptied(self):
        (self.home / '.gemini').mkdir()
        r = self.run_cmd('install', 'gemini')
        self.assertTrue(r['ok'], r)
        p = self.home / '.gemini' / 'settings.json'
        self.assertIn('xiaowei', json.loads(p.read_text('utf-8'))['mcpServers'])
        self.assertEqual(self.backups('gemini'), [])   # 原来没有文件，没什么可备份
        r = self.run_cmd('uninstall', 'gemini')
        self.assertTrue(r['ok'], r)
        self.assertEqual(json.loads(p.read_text('utf-8')), {'mcpServers': {}})


class NewFiles(Base):
    def test_kimi_and_cursor_created_then_emptied(self):
        """Kimi Code（~/.kimi-code/mcp.json）、Cursor（~/.cursor/mcp.json，带 type）本机常常还没有这个文件：建一个，卸掉后只剩空的一栏。"""
        for hid, rel, want in (('kimi', '.kimi-code/mcp.json', {'command': sys.executable, 'args': ['-B', FAKE], 'env': {'VIOLA_FROM': 'x'}}),
                               ('cursor', '.cursor/mcp.json', {'type': 'stdio', 'command': sys.executable, 'args': ['-B', FAKE], 'env': {'VIOLA_FROM': 'x'}})):
            (self.home / rel).parent.mkdir(parents=True, exist_ok=True)
            r = self.run_cmd('install', hid)
            self.assertTrue(r['ok'], r)
            self.assertTrue(r['results'][0]['tried']['ok'], r)
            self.assertEqual(json.loads((self.home / rel).read_text('utf-8'))['mcpServers']['xiaowei'], want)
            self.assertTrue(self.run_cmd('uninstall', hid)['ok'])
            self.assertEqual(json.loads((self.home / rel).read_text('utf-8')), {'mcpServers': {}})

    def test_cursor_existing_file_exact(self):
        orig = b'{\n  "mcpServers": {\n    "github": {\n      "type": "stdio",\n      "command": "npx"\n    }\n  }\n}\n'
        self.assertEqual(self.roundtrip('cursor', '.cursor/mcp.json', orig), orig)


class UserEditsSurvive(Base):
    def test_claude_rewrites_whole_file_then_uninstall(self):
        """Claude Code 自己会重写整个 .claude.json（换缩进、加键）：卸掉时只拿掉我们那一条，它加的都在。"""
        def edit(raw):
            data = json.loads(raw)
            data['numStartups'] = 9
            data['mcpServers']['later'] = {'command': 'uvx', 'args': ['z']}
            data['newKey'] = [1, 2]
            return json.dumps(data, indent=2).encode('utf-8')
        after = json.loads(self.roundtrip('claude', '.claude.json', CLAUDE, user_edit=edit))
        self.assertEqual(after['numStartups'], 9)
        self.assertEqual(list(after['mcpServers']), ['mine', 'later'])
        self.assertEqual(after['newKey'], [1, 2])

    def test_user_adds_entry_after_ours_with_comment(self):
        def edit(raw):
            text = raw.decode('utf-8')
            i = text.index('"xiaowei"')
            end = io.value_end(text, io.skip(text, text.index(':', i) + 1))
            return (text[:end] + ',\r\n        // 我后加的\r\n        "after": { "command": "x" }' + text[end:]).encode('utf-8')
        after = self.roundtrip('gemini', '.gemini/settings.json', GEMINI, user_edit=edit).decode('utf-8')
        self.assertIn('// 我后加的', after)
        self.assertEqual(list(io.parse(after, 'jsonc')['mcpServers']), ['fs', 'after'])
        self.assertIn('// 我自己的注释', after)
        self.assertIn('/* 块注释 */', after)

    def test_codex_user_adds_key_to_our_table_and_new_table(self):
        def edit(raw):
            return raw + b'\n# mine\n[mcp_servers.later]\ncommand = "q"\n'
        after = tomllib.loads(self.roundtrip('codex', '.codex/config.toml', CODEX, user_edit=edit).decode('utf-8'))
        self.assertEqual(set(after['mcp_servers']), {'mine', 'later'})

    def test_user_removed_ours_already(self):
        p = self.put('.claude.json', CLAUDE)
        self.assertTrue(self.run_cmd('install', 'claude')['ok'])
        p.write_bytes(CLAUDE + b'\n')
        r = self.run_cmd('uninstall', 'claude')
        self.assertTrue(r['ok'], r)
        self.assertEqual(p.read_bytes(), CLAUDE + b'\n')
        self.assertFalse(self.run_cmd('status')['hosts'][0]['installed'])


class Refusals(Base):
    def test_unreadable_not_written(self):
        p = self.put('.claude.json', b'{"a": ')
        r = self.run_cmd('install', 'claude')
        self.assertFalse(r['ok'])
        self.assertIn('读不懂', r['results'][0]['why'])
        self.assertEqual(p.read_bytes(), b'{"a": ')
        self.assertEqual(self.backups('claude'), [])

    def test_name_taken_by_user(self):
        orig = b'{"mcpServers": {"xiaowei": {"command": "mine"}}}'
        p = self.put('.claude.json', orig)
        r = self.run_cmd('install', 'claude')
        self.assertFalse(r['ok'])
        self.assertEqual(p.read_bytes(), orig)
        self.assertFalse(self.run_cmd('uninstall', 'claude')['ok'])   # 不是我们装的：卸不了它
        self.assertEqual(p.read_bytes(), orig)

    def test_toml_inline_table_refused(self):
        orig = b'mcp_servers = { mine = { command = "x" } }\n'
        p = self.put('.codex/config.toml', orig)
        r = self.run_cmd('install', 'codex')
        self.assertFalse(r['ok'])
        self.assertEqual(p.read_bytes(), orig)

    def test_servers_not_object(self):
        orig = b'{"mcpServers": []}'
        p = self.put('.claude.json', orig)
        self.assertFalse(self.run_cmd('install', 'claude')['ok'])
        self.assertEqual(p.read_bytes(), orig)

    def test_manual_hosts_not_written(self):
        (self.home / '.trae').mkdir()
        r = self.run_cmd('install', 'trae')
        self.assertFalse(r['ok'])
        self.assertEqual([x.name for x in (self.home / '.trae').iterdir()], [])

    def test_only_named_hosts_written(self):
        self.put('.claude.json', CLAUDE)
        self.put('.codex/config.toml', CODEX)
        self.assertTrue(self.run_cmd('install', 'claude')['ok'])
        self.assertEqual((self.home / '.codex' / 'config.toml').read_bytes(), CODEX)

    def test_bad_ids(self):
        self.assertFalse(self.run_cmd('install', '../x')['ok'])
        self.assertFalse(self.run_cmd('answer', 'maybe')['ok'])


class TryAndStatus(Base):
    def test_try_runs_what_the_file_says(self):
        log = self.tmp / 'calls.txt'
        os.environ['FAKE_VIOLA_LOG'] = str(log)
        self.put('.claude.json', CLAUDE)
        r = self.run_cmd('install', 'claude')
        self.assertTrue(r['results'][0]['tried']['ok'], r)
        self.assertEqual(log.read_text('utf-8').split(), ['initialize', 'notifications/initialized', 'tools/list', 'tools/call'])
        # 文件里那条被改坏了：试一句照实说起不来
        p = self.home / '.claude.json'
        data = json.loads(p.read_text('utf-8'))
        data['mcpServers']['xiaowei']['command'] = str(self.tmp / 'gone.exe')
        p.write_text(json.dumps(data), 'utf-8')
        t = self.run_cmd('try', 'claude')['results'][0]
        self.assertFalse(t['ok'])
        self.assertNotIn(str(self.tmp), t['why'])   # 给人看的话不带本机路径

    def test_status_and_answer(self):
        (self.home / '.codex').mkdir()
        s = self.run_cmd('status')
        self.assertIsNone(s['asked'])
        rows = {h['id']: h for h in s['hosts']}
        self.assertTrue(rows['codex']['found'])
        self.assertFalse(rows['claude']['found'])
        self.assertEqual(set(rows), {'claude', 'codex', 'gemini', 'opencode', 'kimi', 'cursor', 'trae', 'workbuddy', 'codebuddy'})
        self.run_cmd('answer', 'no')
        self.assertEqual(self.run_cmd('status')['asked'], 'no')

    def test_snippet(self):
        s = self.run_cmd('snippet')
        self.assertEqual(json.loads(s['json'])['mcpServers']['xiaowei']['command'], sys.executable)

    def test_backups_never_overwritten(self):
        p = self.put('.claude.json', CLAUDE)
        for _ in range(3):
            self.assertTrue(self.run_cmd('install', 'claude')['ok'])
            self.assertTrue(self.run_cmd('uninstall', 'claude')['ok'])
        self.assertEqual(len(self.backups('claude')), 6)
        self.assertEqual(p.read_bytes(), CLAUDE)


class ReviewFixes(Base):
    """CodeRabbit 第一轮（PR 3）报的几处，一处一条。"""

    def test_empty_object_whitespace_back(self):
        for orig in (b'{"mcpServers": { }}', b'{\n  "mcpServers": {\n  }\n}\n'):
            self.assertEqual(self.roundtrip('gemini', '.gemini/settings.json', orig), orig)
            shutil.rmtree(self.user, ignore_errors=True)

    def test_inline_comment_before_next_kept(self):
        def edit(raw):
            text = raw.decode('utf-8')
            i = text.index('"xiaowei"')
            end = io.value_end(text, io.skip(text, text.index(':', i) + 1))
            return (text[:end] + ', /* 保留说明 */ "other": {"command": "o"}' + text[end:]).encode('utf-8')
        after = self.roundtrip('gemini', '.gemini/settings.json', b'{"mcpServers": {"a": {"command": "x"}}}', user_edit=edit).decode('utf-8')
        self.assertIn('/* 保留说明 */', after)
        self.assertEqual(list(io.parse(after, 'jsonc')['mcpServers']), ['a', 'other'])

    def test_toml_comment_inside_our_table(self):
        def edit(raw):
            return raw.replace(b'startup_timeout_sec', b'# mine\n\nstartup_timeout_sec') + b'\n# for next\n[x]\ny = 1\n'
        after = self.roundtrip('codex', '.codex/config.toml', CODEX, user_edit=edit).decode('utf-8')
        data = tomllib.loads(after)
        self.assertNotIn('xiaowei', data['mcp_servers'])
        self.assertEqual(data['x'], {'y': 1})
        self.assertIn('# for next', after)

    @unittest.skipUnless(os.name == 'nt', 'Windows 句柄')
    def test_swap_holds_out_other_writers(self):
        p = self.put('.claude.json', CLAUDE)
        handle = io._exclusive(p, False)
        self.assertIsNotNone(handle)
        try:
            with self.assertRaises(PermissionError):
                open(p, 'ab').close()
            tmp = p.with_name('other.tmp')
            tmp.write_bytes(b'{}')
            with self.assertRaises(PermissionError):
                os.replace(tmp, p)
        finally:
            io._k32.CloseHandle(handle)

    def test_host_writes_between_read_and_write(self):
        p = self.put('.claude.json', CLAUDE)
        real, calls = io.load_text, []

        def racing(path):
            got = real(path)
            if not calls:   # 第一次读完，别家改了一下
                calls.append(1)
                p.write_bytes(CLAUDE.replace(b'"numStartups": 3', b'"numStartups": 4'))
            return got
        with patch.object(io, 'load_text', racing):
            self.assertTrue(self.run_cmd('install', 'claude')['ok'])
        data = json.loads(p.read_text('utf-8'))
        self.assertEqual(data['numStartups'], 4)   # 别家那次没丢
        self.assertIn('xiaowei', data['mcpServers'])

    def test_ledger_fails_after_config_written(self):
        p = self.put('.claude.json', CLAUDE)
        real, n = io.save_ledger, []

        def flaky(data):
            n.append(1)
            if len(n) == 2:
                raise OSError('disk full')
            real(data)
        with patch.object(io, 'save_ledger', flaky):
            self.assertFalse(self.run_cmd('install', 'claude')['ok'])
        self.assertIn('xiaowei', json.loads(p.read_text('utf-8'))['mcpServers'])
        self.assertTrue(self.run_cmd('install', 'claude')['ok'])   # 认得出是我们的，补全账本
        self.assertTrue(self.run_cmd('uninstall', 'claude')['ok'])
        self.assertEqual(p.read_bytes(), CLAUDE)

    def test_uninstall_unreadable_keeps_record(self):
        p = self.put('.claude.json', CLAUDE)
        self.assertTrue(self.run_cmd('install', 'claude')['ok'])
        p.write_bytes(b'{"broken": ')
        r = self.run_cmd('uninstall', 'claude')
        self.assertFalse(r['ok'])
        self.assertEqual(p.read_bytes(), b'{"broken": ')
        self.assertIn('claude', io.ledger()['hosts'])

    def test_try_tool_error_is_failure(self):
        self.put('.claude.json', CLAUDE)
        os.environ['FAKE_VIOLA_TOOL_ERROR'] = '1'
        try:
            r = self.run_cmd('install', 'claude')
        finally:
            del os.environ['FAKE_VIOLA_TOOL_ERROR']
        self.assertFalse(r['results'][0]['tried']['ok'])

    def test_close_error_keeps_result(self):
        self.put('.claude.json', CLAUDE)
        from plugins.mcp import rpc
        with patch.object(rpc.Session, 'close', side_effect=RuntimeError('job not empty')):
            r = self.run_cmd('install', 'claude')
        self.assertTrue(r['results'][0]['tried']['ok'], r)

    def test_status_reads_current_file(self):
        p = self.put('.claude.json', CLAUDE)
        self.assertTrue(self.run_cmd('install', 'claude')['ok'])
        rows = {h['id']: h for h in self.run_cmd('status')['hosts']}
        self.assertTrue(rows['claude']['installed'])
        p.write_bytes(CLAUDE)   # 用户自己删掉了
        rows = {h['id']: h for h in self.run_cmd('status')['hosts']}
        self.assertFalse(rows['claude']['installed'])
        self.assertTrue(self.run_cmd('install', 'claude')['ok'])   # 能再装
        self.assertIn('xiaowei', json.loads(p.read_text('utf-8'))['mcpServers'])


if __name__ == '__main__':
    unittest.main()
