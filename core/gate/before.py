"""The fence judged before a tool runs, for a harness that asks a program first: each base that can puts this file in every turn as its
PreToolUse hook (core/bases/base.py pre_tool_hook gives the command line: this Python, isolated from the environment). The harness hands the
call over on stdin as JSON ({"tool_name": ..., "tool_input": {...}}); exit 2 with the reason on stderr turns the call down before anything is
read or written, exit 0 lets it run. The desk's own fence (core/desk/job.py, facts.fenced on the tool event) stays as the second layer.

Whatever goes wrong here turns the call down (exit 2): a call that could not be judged is not run. Only a hook that never starts (no Python
where the harness looks) lets the call through, and then the second layer still stops the turn."""
import json
import sys
from pathlib import Path

CANON = dict(read='read', write='write', edit='write', multiedit='write', notebookedit='write', apply_patch='write', write_file='write', replace='write',
             bash='shell', shell='shell', powershell='shell', exec_command='shell', run_command='shell', run_shell_command='shell', terminal='shell')   # what the harnesses call their tools in a hook
NOT_JUDGED = '软件没看懂这次要用的工具和参数，为了不碰到只有用户能改的地方，没让它执行。换一个写法再试。'


def judge(raw, canon_of=None):
    """(exit code, words for the harness): 2 and why when the fence stops this call, 0 and '' when it may run. canon_of: a base's own
    naming of its tools, where the caller has one (a hook has none: CANON)."""
    from core.gate import facts
    try:
        got = json.loads(raw.decode('utf-8', 'replace') if isinstance(raw, bytes) else raw)
        name, args = got.get('tool_name'), got.get('tool_input')
        if isinstance(args, str):   # a harness that hands a command as plain text
            args = dict(command=args)
        if not isinstance(name, str) or not isinstance(args, dict):
            raise ValueError('not a tool call')
        why = facts.fenced((canon_of and canon_of(name, args)) or CANON.get(name.lower()), args, got.get('cwd'))   # a picture too: one in the user's places is theirs
        return (2, facts.VOICE_BACK if why == facts.VOICE_WHY else why) if why else (0, '')   # the computer's own speech: what to put to the user instead
    except Exception:   # noqa: BLE001  not judged is not run
        return 2, NOT_JUDGED


def main():
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    try:
        code, why = judge(sys.stdin.buffer.read())
    except Exception:   # noqa: BLE001
        code, why = 2, NOT_JUDGED
    if why:
        sys.stderr.buffer.write(why.encode('utf-8'))
        sys.stderr.flush()
    return code


if __name__ == '__main__':
    sys.exit(main())
