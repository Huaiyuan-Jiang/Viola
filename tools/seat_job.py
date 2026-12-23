"""The job object a member's harness runs in, named after the harness's pid (core/bases/base.py bind): an MCP server the harness starts can
tell that it runs under a member (headless/link.py under_member) and not offer the software back, even when it is passed no environment."""
import ctypes

NAME = 'Local\\XiaoweiSeat-{pid}'
TAKEN = 183   # ERROR_ALREADY_EXISTS
_SA = []


def query_only():
    """SECURITY_ATTRIBUTES (by reference) whose descriptor lets anyone, the owner included, only query: the handle the creator gets keeps
    every right. None (the default descriptor) when it cannot be made."""
    from ctypes import wintypes as w
    if not _SA:
        class SA(ctypes.Structure):
            _fields_ = [('nLength', w.DWORD), ('lpSecurityDescriptor', ctypes.c_void_p), ('bInheritHandle', w.BOOL)]
        try:
            a = ctypes.WinDLL('advapi32', use_last_error=True)
            a.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [w.LPCWSTR, w.DWORD, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p]
            sd = ctypes.c_void_p()
            ok = a.ConvertStringSecurityDescriptorToSecurityDescriptorW('D:P(A;;0x4;;;OW)(A;;0x4;;;WD)', 1, ctypes.byref(sd), None)
            _SA.append(SA(ctypes.sizeof(SA), sd, False) if ok else None)   # made once, kept for the life of the process
        except (OSError, AttributeError):
            _SA.append(None)
    return ctypes.byref(_SA[0]) if _SA[0] is not None else None


def named(k32, proc):
    """A name already taken is not shared: unnamed then. Anyone may only look at it (JOB_OBJECT_QUERY, the owner too): another process of the
    user can neither change it nor its access."""
    ctypes.set_last_error(0)
    job = k32.CreateJobObjectW(query_only(), NAME.format(pid=proc.pid))
    if job and ctypes.get_last_error() == TAKEN:
        k32.CloseHandle(job)
        job = None
    return job or k32.CreateJobObjectW(None, None)


def install():
    from core.bases import base
    base.bind.named = named
