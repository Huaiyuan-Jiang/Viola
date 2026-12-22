"""A routed turn reuses the parent driver's stream and tool contract."""
import json

from .base import Stop


class RouteBase:
    def before(self, work):
        self.route = None

    def preflight(self, model):
        self.route = self.resolve_route(model)

    def kept_env(self):
        return ()

    def env(self):
        return {**super().env(), **self.route_env()}

    def argv(self, prompt, session, model):
        self.preflight(model)
        args = super().argv(prompt, session, self.route['model'])
        if '--settings' in args:   # one --settings only: the route's carries the PreToolUse hook as well (route_flags)
            del args[args.index('--settings'):args.index('--settings') + 2]
        return args + self.route_flags(self.route, args)

    def parse(self, line):
        try:
            msg = json.loads(line)
        except ValueError:
            return []
        if not isinstance(msg, dict) or msg.get('type') == 'rate_limit_event':
            return []
        if msg.get('type') == 'system' and msg.get('subtype') == 'init':
            if msg.pop('apiKeySource', None) not in self.key_sources:
                raise Stop('订阅没有使用指定的 API Key，已停下。')
        if msg.get('type') == 'assistant' and msg.get('error'):
            if self.is_quota(msg):
                self.limit = {}
            return []
        if msg.get('type') == 'result' and self.is_quota(msg):
            msg['api_error_status'] = 429
        return super().parse(json.dumps(msg))

    def judge(self, session, started):
        result = super().judge(session, started)
        return (result[0], '订阅额度已用完。' if result[0] == 'quota' else '订阅未能完成这一轮。') if result and result[0] != 'cut' else result
