import os

# the window's key for its receipts (core/gate/facts.py), handed down in the environment of the window's own processes only;
# out of this process's environment as soon as any of core loads, before anything it starts could be given a copy.
WINDOW_KEY = os.environ.pop('CREATOR_WINDOW_KEY', '')
BROWSER = os.environ.pop('CREATOR_BROWSER', '')   # the built-in browser's pipe and key (shell/browser/host.cjs), the same way: for plugins only, never a member

# a .pth or usercustomize in the user's own Python folder (%APPDATA%/Python/Python313/site-packages, a member can write it)
# runs in every Python started with the user site on; the bundled runtime has no ._pth, so it is on. Nothing core starts reads it.
os.environ['PYTHONNOUSERSITE'] = '1'
