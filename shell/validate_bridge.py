"""Run both acceptance commands under the read-only desktop-window watcher."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from process_support import contain_process

HERE=Path(__file__).resolve().parent
HIDE=getattr(subprocess,'CREATE_NO_WINDOW',0)


def main():
    sys.stdout.reconfigure(encoding='utf-8')
    guard=contain_process()
    local=HERE/'自查'/'local'/('bridge-check-'+str(time.time_ns()));local.mkdir(parents=True)
    report=HERE/'自查'/'桥接窗口监视.json';stop=local/'stop'
    watcher=subprocess.Popen([sys.executable,'-B','window_watch.py',str(report),str(stop)],cwd=HERE,
                             stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,creationflags=HIDE)
    resultfile=HERE/'自查'/'桥接验收结果.json'
    previous=json.loads(resultfile.read_text(encoding='utf-8')) if resultfile.exists() else None
    only_window='--window-only' in sys.argv
    results=[r for r in previous['commands'] if r['command']=='npm test'] if only_window and previous else []
    try:
        time.sleep(.4)
        if watcher.poll() is not None:raise RuntimeError('桌面窗口监视没有启动。')
        import shutil
        node=shutil.which('node')
        npm=Path(shutil.which('npm.cmd')).parent/'node_modules'/'npm'/'bin'/'npm-cli.js'
        commands=[('npm run check:window',['run','check:window'])] if only_window else [('npm test',['test']),('npm run check:window',['run','check:window'])]
        for label,args in commands:
            began=time.monotonic()
            proc=subprocess.Popen([node,str(npm),*args],cwd=HERE,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,
                                  creationflags=HIDE,env=dict(os.environ,PYTHONIOENCODING='utf-8'))
            output,_=proc.communicate(timeout=420)
            text=output.decode('utf-8','replace')
            log=HERE/'自查'/('桥接_单元测试.txt' if args==['test'] else '桥接_窗口测试.txt')
            log.write_text(text,encoding='utf-8')
            print(text,flush=True)
            results.append(dict(command=label,exitCode=proc.returncode,seconds=round(time.monotonic()-began,3)))
    finally:
        stop.touch()
        watcher.wait(timeout=10)
        error=watcher.stderr.read().decode('utf-8','replace');watcher.stderr.close()
        if watcher.returncode:raise RuntimeError('窗口监视失败：'+error)
    visible=json.loads(report.read_text(encoding='utf-8'))
    result=dict(commands=results,windowWatch=visible,previousWindowWatch=previous['windowWatch'] if only_window and previous else None,
                passed=all(r['exitCode']==0 for r in results) and not visible['newVisible'])
    (HERE/'自查'/'桥接验收结果.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(dict(commands=results,newVisible=len(visible['newVisible']),newConsoles=len(visible['newConsoles']))),flush=True)
    return 0 if result['passed'] else 1


if __name__=='__main__':sys.exit(main())
