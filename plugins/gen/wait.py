"""Run by the software's `later`, outside the plugin: python -B wait.py WORK JOB_FILE [URL…]. Sends the job once, waits,
downloads, records; with URLs, only downloads those results into place (for `gen keep` of a result too big to fetch in the plugin).

Started as a script, it loads its own folder as a package first so drive.py's relative imports work."""
import importlib.util
import sys
from pathlib import Path


def own(name, here=Path(__file__).resolve().parent):
    spec = importlib.util.spec_from_file_location(name, here / ('__init__.py' if name == '_creator_gen' else f'{name.split(".")[1]}.py'),
                                                  submodule_search_locations=[str(here)] if name == '_creator_gen' else None)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


if __name__ == '__main__':
    own('_creator_gen')
    sys.exit(own('_creator_gen.drive').main(sys.argv[1:]))
