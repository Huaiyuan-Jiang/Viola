"""跑一组 unittest 测试，可选跳过反向变异测试。test_fast.py、test_release.py 和 shell/tests/run.cjs 都靠它。

用法：
  python -B tools/run_unit.py [--skip-reverse] test_project test_seats ...   核心 tests/ 下点名的文件
  python -B tools/run_unit.py --discover shell [--skip-reverse] [--pattern test_bridge.py]   shell/tests 下的（窗口的 Python 单测）

反向变异测试有两种写法，都认：核心里方法体调了 helpers.survivors(...) 的；窗口里名字以 Reverse 开头的类（把源码改坏再 exec 重跑）。
它们一条就要几分钟，快跑跳过，发布全跑照跑。按代码认，不按清单认，以后新加的不用登记。

按组跑、边跑边记：一个测试模块一组；方法上带 unit_group 属性的按它分组（tests/test_plugins.py 每个插件一组）。每组开始、结束往输出打一行，
结果文件（--results，不写就放 tools/_runs/单测/ 下）每组跑完重写一次：跑完的组各记开始、结束、秒数、过没过，正在跑的那组记在「在跑」里。
中途卡住或被停，前面跑完的照样留着，也看得出停在哪一组。
"""
import argparse
import inspect
import json
import os
import sys
import time
import unittest
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def cases(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from cases(item)
        else:
            yield item


def is_reverse(case):
    if type(case).__name__.startswith('Reverse'):
        return True
    method = getattr(case, getattr(case, '_testMethodName', ''), None)
    try:
        return 'survivors(' in inspect.getsource(method)
    except (TypeError, OSError):
        return False


def group_of(case):
    """这条测试归哪一组：方法上写了 unit_group 就按它，不然按它所在的模块。"""
    method = getattr(case, getattr(case, '_testMethodName', ''), None)
    named = getattr(method, 'unit_group', None)
    if named:
        return f'{type(case).__module__} {named}'
    return case.id() if type(case).__name__ == '_FailedTest' else type(case).__module__   # 导不进来的模块：它自己一组


def now():
    return datetime.now().astimezone().isoformat(timespec='seconds')


class Progress:
    """结果文件：每次改动整份重写（先写旁边的临时文件再换上），被停时文件里是最后一次写好的样子。"""

    def __init__(self, path, names):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.data = {'测试': names, '开始': now(), '结束': None, '通过': None, '在跑': {'组': '加载测试', '开始': now()}, '组': []}
        self.save()

    def save(self):
        """有人正开着结果文件看（Windows 上这时换不掉它），等一会儿再试；几次都不成就跳过这一次：记时不能让测试停下。"""
        text = json.dumps(self.data, ensure_ascii=False, indent=1)
        part = self.path.with_name(f'{self.path.name}.{os.getpid()}.part')
        for pause in (0, 0.05, 0.2, 0.5):
            time.sleep(pause)
            try:
                part.write_text(text, encoding='utf-8')
                os.replace(part, self.path)
                return True
            except OSError:
                continue
        try:
            part.unlink()
        except OSError:
            pass
        return False


def prune(folder, days=7):
    """默认放结果文件的文件夹只留最近几天的：快跑一次起一百来个进程，每个一份。"""
    cutoff = time.time() - days * 86400
    for path in [*folder.glob('*.json'), *folder.glob('*.part')]:
        try:
            if path.stat().st_mtime < cutoff:
                path.unlink()
        except OSError:
            pass


class Group(unittest.TestSuite):
    """测试分组：开始和结束各输出一行，并写入结果文件。
    unittest 换到下一个类时才收上一个类（tearDownClass），所以一组最后那个类的清理算在下一组头上，最后一组的清理不在任何一组里；
    同一个类拆进几组（按 unit_group 分的）时它的 setUpClass 每组各跑一次。"""

    def __init__(self, name, tests, progress):
        super().__init__(tests)
        self.name, self.progress = name, progress

    def run(self, result, debug=False):
        counts = lambda: (result.testsRun, len(result.failures), len(result.errors), len(result.skipped), len(result.unexpectedSuccesses))  # noqa: E731
        start, before = time.monotonic(), counts()
        self.progress.data['在跑'] = {'组': self.name, '开始': now()}
        self.progress.save()
        print(f'\n[组 开始 {time.strftime("%H:%M:%S")}] {self.name}', flush=True)
        cut = True
        try:
            out = super().run(result, debug)
            cut = False
            return out
        finally:   # Ctrl+C 这类打断也记一笔；进程被直接结束时这里不跑，结果文件里留着「在跑」
            ran, failed, errors, skipped, unexpected = (a - b for a, b in zip(counts(), before))
            secs = round(time.monotonic() - start, 1)
            verdict = '中断' if cut else '过' if not (failed or errors or unexpected) else '没过'
            self.progress.data['组'].append({'组': self.name, '开始': self.progress.data['在跑']['开始'], '结束': now(), '秒': secs,
                                            '条': ran, '没过': failed + unexpected, '出错': errors, '跳过': skipped, '结果': verdict})
            self.progress.data['在跑'] = None
            self.progress.save()
            print(f'\n[组 结束 {time.strftime("%H:%M:%S")}] {self.name} {secs} 秒 {verdict} {ran} 条', flush=True)


def grouped(picked, progress):
    """按组排好（组的先后照第一次出现的先后，组里照原来的顺序）。"""
    groups = {}
    for case in picked:
        groups.setdefault(group_of(case), []).append(case)
    return unittest.TestSuite(Group(name, tests, progress) for name, tests in groups.items())


def main():
    os.environ['CREATOR_KEEP_OLD_FOLDERS'] = '1'   # core/old_folders.py: a test never moves this computer's real folders
    try:   # 直接跑、输出又重定向到代码页写不出中文的地方：照样跑，写不出的字换成转义
        sys.stdout.reconfigure(errors='backslashreplace')
    except (AttributeError, ValueError):
        pass
    parser = argparse.ArgumentParser()
    parser.add_argument('--skip-reverse', action='store_true')
    parser.add_argument('--discover', help='相对仓库根的文件夹：跑它下面 tests/ 里的全部测试')
    parser.add_argument('--pattern', default='test*.py', help='和 --discover 一起用：只跑名字合这个的文件')
    parser.add_argument('--results', help='结果文件（JSON）：每组跑完重写一次。不写就放 tools/_runs/单测/ 下')
    parser.add_argument('modules', nargs='*')
    args = parser.parse_args()
    default = ROOT / 'tools' / '_runs' / '单测' / f'{time.strftime("%Y%m%d_%H%M%S")}_{os.getpid()}.json'
    results = Path(args.results).resolve() if args.results else default   # 先定好绝对路径：下面要换当前目录
    if not args.discover and not args.modules:
        parser.error('点名要跑的测试文件，或者用 --discover')
    if not args.results:
        prune(default.parent)
    progress = Progress(results, args.modules or [f'--discover {args.discover} --pattern {args.pattern}'])   # 加载就卡住也看得出来
    if args.discover:
        base = ROOT / args.discover
        os.chdir(base)
        sys.path[:0] = [str(base), str(ROOT)]
        loaded = unittest.defaultTestLoader.discover('tests', pattern=args.pattern, top_level_dir=str(base / 'tests'))
    else:
        if not args.modules:
            parser.error('点名要跑的测试文件，或者用 --discover')
        os.chdir(ROOT / 'tests')
        sys.path[:0] = [str(ROOT / 'tests'), str(ROOT)]
        loaded = unittest.defaultTestLoader.loadTestsFromNames(args.modules)
    picked, skipped = [], []
    for case in cases(loaded):
        (skipped if args.skip_reverse and is_reverse(case) else picked).append(case)
    if skipped:
        print('跳过反向变异测试：' + '、'.join(c.id() for c in skipped), flush=True)
    progress.data['在跑'] = None
    progress.save()
    print(f'结果文件：{results}', flush=True)
    result = unittest.TextTestRunner(verbosity=1, stream=sys.stdout, durations=10).run(grouped(picked, progress))   # 最慢的 10 条，好知道时间花在哪
    ok = result.wasSuccessful() and bool(picked)
    progress.data.update(结束=now(), 通过=ok)
    progress.save()
    sys.exit(0 if ok else 1)


if __name__ == '__main__':
    main()
