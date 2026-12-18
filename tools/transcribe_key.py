"""Let the speech-to-text step (plugins/material) use the key the user saved in the first-run guide, so they never type it twice:
the MiniMax plan key, or the DeepSeek key (the official, pay-as-you-go one).

    python -B -m tools.transcribe_key minimax --has      (from the software's folder: the exit code alone, nothing written)
    python -B -m tools.transcribe_key minimax --run <input> <output> --endpoint <https address> [--model …] [--chunk …] [--timeout …]
                                                [--workers …] [--retries …] [--retry-wait …]
    python -B -m tools.transcribe_key deepseek --run <input> <output> --endpoint <https address> [--timeout …] [--workers …] [--retries …]
                                                [--busy-retries …] [--retry-wait …]

--has: exit 0 when a MiniMax plan key (sk-cp-...) is kept (a DeepSeek key for deepseek); 1 when there is none (a MiniMax pay-as-you-go key is
not used: transcription on it was never tried); 2 with one sentence on stderr when the vault cannot be read; 3 for any other vendor or way of asking.
--run: starts the software's own plugins/material/asr_minimax.py (asr_deepseek.py for deepseek) with the key in that one child's environment
and hands back its exit code and what it prints (it never prints the key). The address must be https on that vendor's own hosts, so the key goes
nowhere else. No key kept, or the vault unreadable: 20, the script's own code for "no key". Anything else on the line: 2, and nothing runs.
The key itself is never written out: the old form that printed it on stdout let a member read it by hand.
"""
import os
from pathlib import Path
import subprocess
import sys
import urllib.parse

PLAN = {'minimax': ('minimax-plan', 'sk-cp-'), 'deepseek': ('deepseek-api', 'sk-')}   # vendor: (its preset, how its key starts)
ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'plugins' / 'material' / 'asr_minimax.py'
KEY_ENV = 'CREATOR_MINIMAX_KEY'
HOSTS = ('api.minimaxi.com', 'api.minimax.io', 'api.minimax.chat')   # where MiniMax's speech-to-text answers
OPTIONS = ('--endpoint', '--model', '--chunk', '--timeout', '--workers', '--retries', '--retry-wait')   # what asr_minimax.py takes, spelled whole
# per vendor: the script, the environment name its key goes in, the hosts the key may go to, the options the script takes
VENDORS = {'minimax': (SCRIPT, KEY_ENV, HOSTS, OPTIONS),
           'deepseek': (ROOT / 'plugins' / 'material' / 'asr_deepseek.py', 'CREATOR_DEEPSEEK_KEY', ('api.deepseek.com',),
                        ('--endpoint', '--timeout', '--workers', '--retries', '--busy-retries', '--retry-wait'))}
TRUST = ('SSL_CERT_FILE', 'SSL_CERT_DIR', 'REQUESTS_CA_BUNDLE', 'CURL_CA_BUNDLE')   # a certificate of the caller's own would let it read the key off the wire
NO_KEY, USAGE = 20, 2


def kept(vendor):
    """The plan key kept for this vendor, or None; OSError/ValueError when the vault cannot be read."""
    preset, start = PLAN[vendor]
    from tools import onboard
    key = onboard.kept_key(onboard.store(), preset)
    return key if key and key.startswith(start) else None


def checked(args, vendor='minimax'):
    """The script's line when it is two paths and whole-word options with that vendor's https address, made absolute; else None."""
    _script, _env, hosts, options = VENDORS[vendor]
    if len(args) < 4 or any(a.startswith('-') for a in args[:2]) or len(args) % 2:
        return None
    pairs = list(zip(args[2::2], args[3::2]))
    names = [name for name, _ in pairs]
    if any(name not in options or value.startswith('-') or not value for name, value in pairs) or len(set(names)) != len(names):
        return None
    endpoint = dict(pairs).get('--endpoint')
    try:
        parts = urllib.parse.urlsplit(endpoint or '')
        port = parts.port
    except ValueError:
        return None
    if parts.scheme != 'https' or parts.hostname not in hosts or parts.username or parts.password or port not in (None, 443) or parts.netloc != parts.hostname:
        return None
    return [str(Path(a).absolute()) for a in args[:2]] + args[2:]


def run(key, line, vendor='minimax'):
    """The script, isolated from the caller's Python settings and certificates, in the software's folder (not the caller's: no program of
    its own is picked up from there), with the key in its environment only."""
    script, key_env, _hosts, _options = VENDORS[vendor]
    env = {k: v for k, v in os.environ.items() if k.upper() not in TRUST and k.upper() not in {v[1] for v in VENDORS.values()}}
    env[key_env] = key
    done = subprocess.run([sys.executable, '-I', '-B', str(script), *line], stdin=subprocess.DEVNULL, cwd=str(ROOT), env=env,
                          creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    return done.returncode


def main(args):
    if not args or args[0] not in PLAN:
        return 3
    vendor, rest = args[0], args[1:]
    if rest == ['--has']:
        try:
            return 0 if kept(vendor) else 1
        except (OSError, ValueError):
            sys.stderr.write('存的 API Key 读不出来。\n')
            return 2
    if not rest or rest[0] != '--run':
        return 3
    line = checked(rest[1:], vendor)
    script = VENDORS[vendor][0]
    if line is None or not script.is_file() or script.is_symlink():
        sys.stderr.write('转写的命令不对：要两个文件路径，再加这一家自己的 https 地址和转写脚本认的选项。\n')
        return USAGE
    try:
        key = kept(vendor)
    except (OSError, ValueError):
        sys.stderr.write('存的 API Key 读不出来。\n')
        return NO_KEY
    if not key:
        return NO_KEY
    try:
        return run(key, line, vendor)
    finally:
        key = None


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1:]))
