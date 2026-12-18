"""从源码抽取纯判断。绝不 import 守门模块或实例化队列。"""
import ast
import re
from pathlib import Path


class Unreadable(ValueError):
    pass


SAFE_CALLS = {'any', 'all', 'bool', 'set', 'next', 'reversed', 'len', 'enumerate'}
SAFE_ATTRS = {'compile', 'fullmatch', 'search', 'match', 'split', 'lower',
              'upper', 'removesuffix', 'startswith', 'append', 'join', 'partition'}


def checked(node):
    for part in ast.walk(node):
        if isinstance(part, (ast.Import, ast.ImportFrom, ast.Global, ast.Nonlocal,
                             ast.With, ast.Try, ast.Lambda, ast.ClassDef)):
            raise Unreadable('判断代码结构变化，无法安全读取。')
        if isinstance(part, ast.Attribute) and part.attr not in SAFE_ATTRS | {'I'}:
            raise Unreadable('判断代码包含未支持的属性：' + part.attr)
        if isinstance(part, ast.Name) and part.id.startswith('__'):
            raise Unreadable('判断代码包含不允许的名称。')
        if isinstance(part, ast.Call):
            f = part.func
            if not (isinstance(f, ast.Name) and f.id in SAFE_CALLS | {'ffmpeg_blocked', 'option'}
                    or isinstance(f, ast.Attribute) and f.attr in SAFE_ATTRS):
                raise Unreadable('判断代码包含未支持的调用：' + ast.unparse(f))
    return node


class Rules:
    def __init__(self, path, functions):
        self.path = Path(path)
        self.text = self.path.read_text(encoding='utf-8-sig')
        tree = ast.parse(self.text)
        self.nodes = {}
        self.env = {'re': re, '__builtins__': {k: globals()['__builtins__'][k]
                    for k in SAFE_CALLS}}  # 本模块由正常 Python 导入。
        for node in tree.body:
            if isinstance(node, ast.Assign):
                names = [n.id for t in node.targets for n in ast.walk(t) if isinstance(n, ast.Name)]
                if names and all(n.isupper() for n in names) and not any(n in {'HERE', 'LOG', 'INBOX', 'ALLOW'} for n in names):
                    try:
                        checked(node)
                        exec(compile(ast.Module(body=[node], type_ignores=[]), str(path), 'exec'), self.env)
                        for n in names:
                            self.nodes[n] = node
                    except (Unreadable, NameError):
                        pass
            if isinstance(node, ast.FunctionDef) and node.name in functions:
                checked(node)
                exec(compile(ast.Module(body=[node], type_ignores=[]), str(path), 'exec'), self.env)
                self.nodes[node.name] = node
        if not all(f in self.nodes for f in functions):
            raise Unreadable('缺少预期的纯判断函数。')

    def call(self, name, *args):
        try:
            return self.env[name](*args)
        except Exception as e:
            raise Unreadable('源码判断无法求值：' + type(e).__name__) from e

    def evidence(self, name):
        n = self.nodes[name]
        return {'file': str(self.path), 'line': n.lineno, 'end_line': n.end_lineno,
                'quote': ast.get_source_segment(self.text, n)[:300]}

    def constants(self):
        return {k: v for k, v in self.env.items() if k.isupper() and isinstance(v, (int, float))}


def shim_parity(guard, path):
    text = Path(path).read_text(encoding='utf-8-sig')
    for cs, py in [('Sw', 'SW'), ('VideoOk', 'VIDEO_OK'), ('ImageOk', 'IMAGE_OK'),
                   ('AudioOk', 'AUDIO_OK'), ('Audio', 'AUDIO'), ('Av', 'AV'), ('Image', 'IMAGE')]:
        m = re.search(r'\b' + cs + r' = new Regex\(@"([^"]+)"', text)
        if not m or m[1] != guard.env[py].pattern:
            raise Unreadable('shim 与常驻守门的正则不同，无法确认入口判断。')
    for cs, py in [('PictureFmt', 'PICTURE_FMT'), ('PlainFmt', 'PLAIN_FMT')]:
        m = re.search(r'\b' + cs + r' = \{([^}]+)\}', text)
        if not m or set(re.findall(r'"([^"]+)"', m[1])) != set(guard.env[py]):
            raise Unreadable('shim 与常驻守门的格式名单不同。')
    m = re.search(r'\bFlags = \((.*?)\)\.Split', text, re.S)
    if not m or set(''.join(re.findall(r'"([^"]*)"', m[1])).split()) != guard.env['FLAGS']:
        raise Unreadable('shim 与常驻守门的参数名单不同。')
    return text
