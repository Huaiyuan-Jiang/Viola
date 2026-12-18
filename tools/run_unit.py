"""跑一组 unittest 测试，可选跳过反向变异测试。test_fast.py、test_release.py 和 shell/tests/run.cjs 都靠它。

用法：
  python -B tools/run_unit.py [--skip-reverse] test_project test_seats ...   核心 tests/ 下点名的文件
  python -B tools/run_unit.py --discover shell [--skip-reverse] [--pattern test_bridge.py]   shell/tests 下的（窗口的 Python 单测）

反向变异测试有两种写法，都认：核心里方法体调了 helpers.survivors(...) 的；窗口里名字以 Reverse 开头的类（把源码改坏再 exec 重跑）。
它们一条就要几分钟，快跑跳过，发布全跑照跑。按代码认，不按清单认，以后新加的不用登记。
"""
import argparse
import inspect
import os
import sys
import unittest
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


def main():
    os.environ['CREATOR_KEEP_OLD_FOLDERS'] = '1'   # core/old_folders.py: a test never moves this computer's real folders
    parser = argparse.ArgumentParser()
    parser.add_argument('--skip-reverse', action='store_true')
    parser.add_argument('--discover', help='相对仓库根的文件夹：跑它下面 tests/ 里的全部测试')
    parser.add_argument('--pattern', default='test*.py', help='和 --discover 一起用：只跑名字合这个的文件')
    parser.add_argument('modules', nargs='*')
    args = parser.parse_args()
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
    result = unittest.TextTestRunner(verbosity=1, stream=sys.stdout, durations=10).run(unittest.TestSuite(picked))   # 最慢的 10 条，好知道时间花在哪
    sys.exit(0 if result.wasSuccessful() and picked else 1)


if __name__ == '__main__':
    main()
