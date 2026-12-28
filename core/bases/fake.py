"""The scripted base: same contract as a real harness, driven by fake_agent.py. Costs nothing."""
import json
import os
import sys

from . import fake_agent, lowbox
from .base import Base, pre_tool_hook


class Fake(Base):
    name, title = 'fake', '假底座'
    billed = False   # scripted turns, no route at all
    effort_how = 'flag'   # two levels, so a test sees one handed on (the round's record) without a real model

    def efforts(self, model):
        return ['low', 'high']

    def env(self):
        return dict(super().env(), **({} if os.environ.get('FAKE_NO_HOOK') == '1' else dict(FAKE_PRE_TOOL=pre_tool_hook())))   # fake_agent runs it as a harness runs its hook

    @property
    def judges_first(self):   # fake_agent.turned_down plays the PreToolUse hook, unless a test plays a harness without one
        return os.environ.get('FAKE_NO_HOOK') != '1'
    canon = dict(write='write', view='read_image', shell='shell')
    stdin_prompt = True
    blind_sign = 'takes no images'
    delegates = ('spawn',)

    def argv(self, prompt, session, model):
        return [sys.executable, '-B', fake_agent.__file__, str(model), *([session] if session else [])]

    def parse(self, line):
        try:
            msg = json.loads(line)
        except ValueError:
            return []
        if 'session' in msg:
            return [dict(kind='session', id=msg['session'])]
        if 'usage' in msg:
            return [dict(kind='usage', **msg['usage'])]
        if 'say' in msg:
            return [dict(kind='say', text=msg['say'])]
        if 'tool' in msg:
            return [dict(kind='tool', id=msg['id'], name=msg['tool'], args=msg['args'])]
        return [dict(kind='tool_end', id=msg['tool_end'], ok=msg.get('ok', True), text=msg['text'])]

    def judge(self, session, started):
        self.accepted = True   # the scripted process recorded the entire prompt before writing this verdict
        state = json.loads(((lowbox.home('fake') or fake_agent.home()) / f'{session}.json').read_text(encoding='utf-8'))   # where it ran (low integrity: lowbox's)
        return tuple(state['verdict']) if state.get('verdict') else None

    def conditions(self, work=None):
        return ['这是不调模型的假底座，照脚本演。']

    def usable(self):
        return True, ''

