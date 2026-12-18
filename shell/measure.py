"""Windows private bytes for specified PIDs. Standard library only."""
import ctypes
from ctypes import wintypes as w
import json
import sys


def memory(pid):
    class COUNTERS(ctypes.Structure):
        _fields_ = [('cb',w.DWORD),('faults',w.DWORD)] + [(n,ctypes.c_size_t) for n in ('peakws','ws','peakpaged','paged','peaknonpaged','nonpaged','pagefile','peakpagefile','private')]
    k=ctypes.WinDLL('kernel32',use_last_error=True)
    k.OpenProcess.argtypes=[w.DWORD,w.BOOL,w.DWORD];k.OpenProcess.restype=w.HANDLE
    k.CloseHandle.argtypes=[w.HANDLE]
    p=ctypes.WinDLL('psapi',use_last_error=True)
    p.GetProcessMemoryInfo.argtypes=[w.HANDLE,ctypes.c_void_p,w.DWORD]
    handle=k.OpenProcess(0x410,False,pid)
    if not handle:raise ctypes.WinError(ctypes.get_last_error())
    try:
        info=COUNTERS();info.cb=ctypes.sizeof(info)
        if not p.GetProcessMemoryInfo(handle,ctypes.byref(info),info.cb):raise ctypes.WinError(ctypes.get_last_error())
        return dict(pid=pid,privateBytes=info.private,workingSetBytes=info.ws)
    finally:k.CloseHandle(handle)


if __name__=='__main__':
    print(json.dumps([memory(int(pid)) for pid in sys.argv[1:]]))
