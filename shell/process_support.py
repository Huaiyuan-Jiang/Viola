"""JSONL bridge. Only CLI and on-disk records cross the core boundary."""
import ctypes
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading
import time
import uuid

ROOT = Path(__file__).resolve().parent.parent
FLAGS = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0


def contain_process(process_handle=None):
    """Windows job owns this bridge and all future children, including on hard kill."""
    if os.name != 'nt':
        return None
    from ctypes import wintypes as w
    class BASIC(ctypes.Structure):
        _fields_ = [('a', ctypes.c_int64), ('b', ctypes.c_int64), ('flags', w.DWORD),
                    ('min', ctypes.c_size_t), ('max', ctypes.c_size_t), ('count', w.DWORD),
                    ('affinity', ctypes.c_size_t), ('priority', w.DWORD), ('scheduling', w.DWORD)]
    class IO(ctypes.Structure):
        _fields_ = [(n, ctypes.c_uint64) for n in ('r', 'w', 'o', 'rb', 'wb', 'ob')]
    class EXT(ctypes.Structure):
        _fields_ = [('basic', BASIC), ('io', IO), ('process', ctypes.c_size_t),
                    ('job', ctypes.c_size_t), ('peakprocess', ctypes.c_size_t), ('peakjob', ctypes.c_size_t)]
    k = ctypes.WinDLL('kernel32', use_last_error=True)
    k.CreateJobObjectW.restype = w.HANDLE
    k.CreateJobObjectW.argtypes = [ctypes.c_void_p, w.LPCWSTR]
    k.SetInformationJobObject.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD]
    k.AssignProcessToJobObject.argtypes = [w.HANDLE, w.HANDLE]
    k.GetCurrentProcess.restype = w.HANDLE
    handle = k.CreateJobObjectW(None, None)
    info = EXT()
    info.basic.flags = 0x2000 | 0x800  # KILL_ON_JOB_CLOSE；BREAKAWAY_OK：只有明说 CREATE_BREAKAWAY_FROM_JOB 的进程（material 的准备进程）才不跟着收，别的照旧一起收
    if not handle or not k.SetInformationJobObject(handle, 9, ctypes.byref(info), ctypes.sizeof(info)) or not k.AssignProcessToJobObject(handle, process_handle or k.GetCurrentProcess()):
        raise OSError(ctypes.get_last_error(), '无法建立后台进程保护，拒绝启动任务。')
    return handle  # Deliberately held until process exit; closing kills this process too.


def close_job(handle):
    if handle:
        from ctypes import wintypes as w
        k = ctypes.WinDLL('kernel32', use_last_error=True)
        k.CloseHandle.argtypes = [w.HANDLE]
        k.CloseHandle(handle)


def load(path, default=None):
    try:
        return json.loads(path.read_text(encoding='utf-8-sig'))
    except FileNotFoundError:
        return default


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(value, ensure_ascii=False), encoding='utf-8')
    temp.replace(path)


def rows(path):
    try:
        content = path.read_bytes()
    except FileNotFoundError:
        return []
    content = content[:content.rfind(b'\n') + 1].decode('utf-8')   # a last line cut off by a power cut may stop inside a character: left out before decoding
    out = []
    for i, line in enumerate(content.splitlines(keepends=True)):
        if not line.endswith('\n'):
            break  # Never consume a partially written last line.
        event = json.loads(line)
        if not isinstance(event, dict) or not isinstance(event.get('t'), (int, float)) or not isinstance(event.get('kind'), str):
            raise ValueError('事件记录格式损坏：' + path.name)
        out.append((i, event))
    return out


