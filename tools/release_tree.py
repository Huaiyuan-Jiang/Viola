"""列出（或拷出）发布包里的源码文件：取自一个提交，不是工作区。去掉提交里 发布不带.txt 列的那些。

    python -B tools/release_tree.py                      列出当前提交（HEAD）要带的文件，一行一个
    python -B tools/release_tree.py --commit 提交号       列出指定提交的
    python -B tools/release_tree.py --copy 目标           把那个提交的这些文件拷到目标文件夹（目标要是空的或不存在）

只取提交里的内容：工作区里没提交的改动不会混进来，工作区里删掉的文件也不会让拷贝中断。
这里只管源码文件。双击能开的完整发布包还要加桌面壳要用的 Electron、编出启动器、检查、打成压缩包，那几步不在这个工具里。
"""
import argparse
import fnmatch
import subprocess
import sys
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKIP = '发布不带.txt'
GUIDE = '完整说明.md'
POINTER = {'README.md': f'完整说明在 {GUIDE}\n'}   # 仓库里的 README.md 是公开主页，不随包；早先的「先看我」叫人打开它，所以包里放一句话指过去
HIDE = getattr(subprocess, 'CREATE_NO_WINDOW', 0)


def git(root, *args, check=True):
    return subprocess.run(['git', '-C', str(root), *args], capture_output=True, check=check, stdin=subprocess.DEVNULL, creationflags=HIDE)


def commit_of(ref='HEAD', root=ROOT):
    """提交号全名；认不出来就抛 ValueError。"""
    done = git(root, 'rev-parse', '--verify', '--quiet', f'{ref}^{{commit}}', check=False)
    if done.returncode != 0:
        raise ValueError(f'认不出提交 {ref!r}。')
    return done.stdout.decode().strip()


def parse(text):
    return [line.strip() for line in text.splitlines() if line.strip() and not line.lstrip().startswith('#')]


def patterns(commit, root=ROOT):
    """提交里的 发布不带.txt（不读工作区的）。"""
    done = git(root, 'show', f'{commit}:{SKIP}', check=False)
    return parse(done.stdout.decode('utf-8')) if done.returncode == 0 else []


def left_out(rel, pats):
    return any(fnmatch.fnmatchcase(rel, p) for p in pats)


def tracked(commit, root=ROOT):
    """提交里的普通文件。符号链接和子模块不要：发布包不带链接。"""
    out = git(root, 'ls-tree', '-r', '-z', commit).stdout.decode('utf-8')
    files = []
    for entry in out.split('\0'):
        if not entry:
            continue
        meta, rel = entry.split('\t', 1)
        if meta.split()[0] in ('100644', '100755'):
            files.append(rel)
    return files


def shipped(commit, root=ROOT):
    pats = patterns(commit, root)
    return [rel for rel in tracked(commit, root) if not left_out(rel, pats)]


def export(commit, dest, root=ROOT):
    """把这个提交里要带的文件原样写到 dest，再放上 POINTER 那一句话的 README.md（热更新也从这里取，一起带上）。返回从提交里拷了多少个。"""
    dest = Path(dest)
    keep = set(shipped(commit, root))
    count = 0
    with subprocess.Popen(['git', '-C', str(root), 'archive', '--format=tar', commit], stdout=subprocess.PIPE, stdin=subprocess.DEVNULL,
                          creationflags=HIDE) as proc:
        with tarfile.open(fileobj=proc.stdout, mode='r|') as tar:
            for member in tar:
                if not member.isfile() or member.name not in keep:
                    continue
                target = dest / member.name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(tar.extractfile(member).read())
                count += 1
        while proc.stdout.read(1 << 16):   # 归档末尾的补白也读掉，不然 git 写不完，下面一直等
            pass
        if proc.wait() != 0:
            raise RuntimeError('git archive 没有成功。')
    if count != len(keep):
        raise RuntimeError(f'该拷 {len(keep)} 个文件，只拷到 {count} 个。')
    for rel, text in POINTER.items():
        if GUIDE in keep and rel not in keep:
            (dest / rel).write_bytes(text.encode('utf-8'))
    return count


def main():
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    sys.stderr.reconfigure(encoding='utf-8', errors='replace')
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--commit', default='HEAD', help='哪个提交（默认 HEAD）')
    parser.add_argument('--copy', help='拷到这个文件夹')
    args = parser.parse_args()
    try:
        commit = commit_of(args.commit)
    except ValueError as e:
        print(e, file=sys.stderr)
        return 1
    if not args.copy:
        sys.stdout.write(''.join(f'{rel}\n' for rel in shipped(commit)))
        return 0
    dest = Path(args.copy)
    if dest.exists() and any(dest.iterdir()):
        print(f'{dest} 不是空的，没有拷。', file=sys.stderr)
        return 1
    print(f'拷了 {export(commit, dest)} 个文件到 {dest}（提交 {commit[:10]}）。')
    return 0


if __name__ == '__main__':
    sys.exit(main())
