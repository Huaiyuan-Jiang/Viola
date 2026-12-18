"""只读操作系统快照和有边界的一帧硬件探测。只使用标准库。"""
import ctypes
import json
import os
import subprocess
import time


def command(argv, timeout=15):
    p = subprocess.run(argv, capture_output=True, timeout=timeout,
                       creationflags=0x08000000 if os.name == 'nt' else 0)
    return p.returncode, p.stdout.decode('utf-8-sig', 'replace'), p.stderr.decode('utf-8', 'replace')


def cwd(pid):
    if os.name != 'nt':
        try:
            return os.readlink('/proc/%s/cwd' % pid)
        except OSError:
            return None
    # Windows x64 PEB/RTL_USER_PROCESS_PARAMETERS。只读句柄，不挂起进程。
    if ctypes.sizeof(ctypes.c_void_p) != 8:
        return None
    from ctypes import wintypes as w
    k = ctypes.WinDLL('kernel32', use_last_error=True)
    k.OpenProcess.restype = w.HANDLE
    k.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
    k.CloseHandle.argtypes = [w.HANDLE]
    k.ReadProcessMemory.argtypes = [w.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p]
    h = k.OpenProcess(0x410, False, pid)
    if not h:
        return None
    try:
        buf = (ctypes.c_void_p * 6)()
        nt = ctypes.WinDLL('ntdll')
        nt.NtQueryInformationProcess.argtypes = [w.HANDLE, w.ULONG, ctypes.c_void_p, w.ULONG, ctypes.c_void_p]
        if nt.NtQueryInformationProcess(h, 0, buf, ctypes.sizeof(buf), None):
            return None
        def read(addr, size):
            b = ctypes.create_string_buffer(size)
            if not k.ReadProcessMemory(h, addr, b, size, None):
                raise OSError('进程内存不可读')
            return b.raw
        params = int.from_bytes(read(int(buf[1]) + 0x20, 8), 'little')
        desc = read(params + 0x38, 16)
        length, addr = int.from_bytes(desc[:2], 'little'), int.from_bytes(desc[8:], 'little')
        return read(addr, min(length, 32766)).decode('utf-16-le') if length else None
    except (OSError, ValueError, TypeError):
        return None
    finally:
        k.CloseHandle(h)


def processes():
    if os.name != 'nt':
        return [], ['此适配器的实时进程快照只支持 Windows。']
    script = '''[Console]::OutputEncoding=[Text.UTF8Encoding]::new();
    @(Get-CimInstance Win32_Process | ForEach-Object {
      $p=$_; $s=$null
      try {$ts=@((Get-Process -Id $p.ProcessId -ErrorAction Stop).Threads);
        $s=($ts.Count -gt 0 -and @($ts | Where-Object {$_.ThreadState -eq 'Wait' -and $_.WaitReason -eq 'Suspended'}).Count -eq $ts.Count)} catch {}
      @{pid=[int]$p.ProcessId;ppid=[int]$p.ParentProcessId;name=$p.Name;command=$p.CommandLine;
        created=if($p.CreationDate){([DateTimeOffset]$p.CreationDate).ToUnixTimeMilliseconds()/1000.0}else{0};suspended=$s}
    }) | ConvertTo-Json -Compress -Depth 3'''
    try:
        rc, out, err = command(['powershell', '-NoProfile', '-Command', script], 35)
        if rc:
            return [], ['进程快照失败：' + err[-200:]]
        rows = json.loads(out)
        return rows if isinstance(rows, list) else [rows], []
    except (OSError, ValueError, subprocess.TimeoutExpired) as e:
        return [], ['进程快照不可读：' + type(e).__name__]


def probe(exe, guard, queue, shim):
    result = {}
    for encoder in ('h264_nvenc', 'h264_qsv'):
        # 标准流选择语法。仍走配置中的入口，不调用真实二进制，不改缓存。
        args = ['-hide_banner', '-loglevel', 'error', '-f', 'lavfi', '-i',
                'color=size=320x240:rate=1', '-frames:v', '1', '-c:v:0', encoder,
                '-f', 'null', '-']
        safe_cache = 'Regex.Match(" " + string.Join(" ", args), @" -(c:v|vcodec) (\\S+)")' in shim
        if not safe_cache or guard.call('ffmpeg_blocked', args) or queue.call('classify', 'ffmpeg.exe', args) is not None:
            result[encoder] = {'status': 'unknown', 'reason': '无法证明探测不进队列且不写守门缓存，未运行。'}
            continue
        start = time.monotonic()
        try:
            rc, out, err = command([exe] + args, 8)
            result[encoder] = {'status': 'available' if rc == 0 else 'failed',
                               'exit_code': rc, 'stderr': err[:700] + (err[-300:] if len(err)>700 else ''),
                               'seconds': round(time.monotonic()-start, 2), 'cached': False}
        except subprocess.TimeoutExpired:
            result[encoder] = {'status': 'unknown', 'reason': '一帧探测超过 8 秒，已结束本次探测，不能判定硬件故障。'}
        except OSError as e:
            result[encoder] = {'status': 'unknown', 'reason': str(e)}
    return result
