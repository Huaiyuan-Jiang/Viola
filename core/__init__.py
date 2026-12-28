import os
import sys

# the window's key for its receipts (core/gate/facts.py), handed down in the environment of the window's own processes only;
# out of this process's environment as soon as any of core loads, before anything it starts could be given a copy.
WINDOW_KEY = os.environ.pop('CREATOR_WINDOW_KEY', '')
SPEND_KEY = os.environ.pop('CREATOR_SPEND_KEY', '')   # with no window: what every desk of one headless engine marks the user's yes to spending with (desk/priced.py spend_key), the same way
USERS_OWN = os.environ.pop('CREATOR_USERS_OWN', '') == '1'   # the words this command line brings came in where only the user speaks (desk/priced.py proof)
BROWSER = os.environ.pop('CREATOR_BROWSER', '')   # the built-in browser's pipe and key (shell/browser/host.cjs), the same way: for plugins only, never a member

# a .pth or usercustomize in the user's own Python folder (%APPDATA%/Python/Python313/site-packages, a member can write it)
# runs in every Python started with the user site on; the bundled runtime has no ._pth, so it is on. Nothing core starts reads it.
os.environ['PYTHONNOUSERSITE'] = '1'

if sys.platform == 'darwin':   # 从终端、从别的 AI 那边起来的没有窗口替它补 LOCALAPPDATA、APPDATA：这里补成同一处，拼路径的代码都不用改
    from . import onmac  # noqa: F401
