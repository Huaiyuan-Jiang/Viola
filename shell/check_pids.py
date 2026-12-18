"""Read only: verify only the PIDs recorded by this window check have exited."""
import ctypes
from ctypes import wintypes as w
import json
from pathlib import Path
import sys
import time


def alive(pid):
    k=ctypes.WinDLL('kernel32',use_last_error=True)
    k.OpenProcess.argtypes=[w.DWORD,w.BOOL,w.DWORD];k.OpenProcess.restype=w.HANDLE
    k.GetExitCodeProcess.argtypes=[w.HANDLE,ctypes.POINTER(w.DWORD)];k.CloseHandle.argtypes=[w.HANDLE]
    handle=k.OpenProcess(0x1000,False,pid)
    if not handle:return False
    try:
        code=w.DWORD()
        if not k.GetExitCodeProcess(handle,ctypes.byref(code)):raise ctypes.WinError(ctypes.get_last_error())
        return code.value==259
    finally:k.CloseHandle(handle)


if __name__=='__main__':
    target=Path(sys.argv[1]);result=json.loads(target.read_text(encoding='utf-8'))
    if not result.get('done'):sys.exit(1)
    for _ in range(30):
        remaining=[pid for pid in result['ownedPids'] if alive(pid)]
        if not remaining:break
        time.sleep(.1)
    result['remainingOwnedPids']=remaining;result['noOrphans']=not remaining
    target.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(dict(noOrphans=not remaining,remainingOwnedPids=remaining)))
    sys.exit(bool(remaining))
