"""A scripted stand-in for a harness command line: no model, no quota. Used by tests and for UI work.

  python fake_agent.py SCRIPT [SESSION]     (the prompt arrives on stdin)
SCRIPT is JSON: {"turns": [{"say": "...", "write": {"rel/path": value}, "read_image": ["rel"], "blind": false,
                            "aside": "said before acting", "spawn": ["name"], "run": ["command"], "unsaid": ["command"], "background": ["command"], "sleep": 0, "hold": 0, "verdict": ["quota", "detail"], "silent": false, "dead": false, "sent": [{"input": 9}]}, ...]}
"""
import json
import os
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

HIDE = getattr(subprocess, 'CREATE_NO_WINDOW', 0)   # no child may open a console window of its own


def home():
    return Path(os.environ.get('FAKE_HOME') or Path(tempfile.gettempdir()) / 'creator_fake')


def out(**event):
    sys.stdout.write(json.dumps(event, ensure_ascii=False) + '\n')
    sys.stdout.flush()


def turned_down(name, args):
    """Like a harness with a PreToolUse hook (core/gate/before.py, which Claude Code, Codex and Antigravity are given): the fence judges the
    call before it runs. Why when it is turned down, else None. FAKE_NO_HOOK=1 plays a harness without one (tests of the second layer)."""
    hook = os.environ.get('FAKE_PRE_TOOL')   # the command line the fake base gives it (Fake.env)
    if not hook or os.environ.get('FAKE_NO_HOOK') == '1':
        return None
    ran = subprocess.run(hook, shell=True, input=json.dumps(dict(tool_name=name, tool_input=args), ensure_ascii=False).encode('utf-8'), capture_output=True, creationflags=HIDE)
    return ran.stderr.decode('utf-8', 'replace') or '不让执行。' if ran.returncode == 2 else None


def main():
    time.sleep(float(os.environ.get('FAKE_START_DELAY') or 0))   # tests set it to start as slowly as on a busy machine
    script = json.loads(Path(sys.argv[1]).read_text(encoding='utf-8'))
    session = sys.argv[2] if len(sys.argv) > 2 else 'fake_' + uuid.uuid4().hex[:8]
    home().mkdir(parents=True, exist_ok=True)
    state_file = home() / (session + '.json')
    state = json.loads(state_file.read_text(encoding='utf-8')) if state_file.exists() else {'turn': 0, 'prompts': []}
    turn = script['turns'][min(state['turn'], len(script['turns']) - 1)]
    state.update(turn=state['turn'] + 1, verdict=turn.get('verdict'), prompts=state['prompts'] + [sys.stdin.read()])
    state_file.write_text(json.dumps(state, ensure_ascii=False), encoding='utf-8')
    if turn.get('dead'):   # took the message and said nothing back, not even its session
        return
    time.sleep(turn.get('hold', 0))   # took the message, its session not said yet
    out(session=session)
    if turn.get('silent'):
        return
    for command in turn.get('unsaid', []):   # run and never told: a harness that tells of a tool only once it has run (OpenCode), or not at all
        subprocess.run(command, shell=not isinstance(command, list), capture_output=True, timeout=60, creationflags=HIDE)
    for step in turn.get('sent', []):   # how much the model was sent, one entry per step
        out(usage=step)
    if turn.get('aside'):
        out(say=turn['aside'])
    for rel, value in turn.get('write', {}).items():
        out(tool='write', id=rel, args={'path': rel})
        if why := turned_down('write', {'path': rel}):
            out(tool_end=rel, ok=False, text=why)
            continue
        Path(rel).parent.mkdir(parents=True, exist_ok=True)
        Path(rel).write_text(value if isinstance(value, str) else json.dumps(value, ensure_ascii=False), encoding='utf-8')
        out(tool_end=rel, text='ok')
    for rel in turn.get('read_image', []):
        out(tool='view', id=rel, args={'path': rel})
        out(tool_end=rel, text='(image)') if not turn.get('blind') else out(tool_end=rel, ok=False, text='this model takes no images')
    for command in turn.get('background', []):   # moved to the harness's own background and left there (MiniMax Code's bash_background)
        out(tool='bash_background', id='bg ' + str(command), args={'command': command})
        out(tool_end='bg ' + str(command), text='started in the background')
    for name in turn.get('spawn', []):
        out(tool='spawn', id=name, args={'who': name})
        out(tool_end=name, text='started')
    for command in turn.get('run', []):
        out(tool='shell', id=str(command), args={'command': command})
        if why := turned_down('shell', {'command': command}):
            out(tool_end=str(command), ok=False, text=why)
            continue
        done = subprocess.run(command, shell=not isinstance(command, list), capture_output=True, timeout=60, creationflags=HIDE)   # a kit ask waits for its answer: the desk's limits apply, this is only a backstop
        out(tool_end=str(command), ok=done.returncode == 0, text=(done.stdout + done.stderr).decode('utf-8', 'replace')[-2000:])
    time.sleep(turn.get('sleep', 0))
    if turn.get('say'):
        out(say=turn['say'])


if __name__ == '__main__':
    main()
