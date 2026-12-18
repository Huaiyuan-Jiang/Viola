"""打开项目时查一眼：项目根上有没有别的软件自带的外部工具（MCP）配置。只看在不在，不读内容、不跟随链接。

    python -B shell/mcp_project_guard.py 项目文件夹      回一行 JSON：{"found": [...], "text": "要在对话顶部提示的一句"}

这些配置软件一概不用：Claude Code 在软件统一外部工具以后带 --strict-mcp-config（项目带着 .mcp.json 时也带），
OpenCode 每一轮都设 OPENCODE_DISABLE_PROJECT_CONFIG，Codex 只开用户的外部工具清单，dsh、Kimi Code 本来就不读项目里的。
这里只负责让用户知道有这么一份东西。
"""
import json
import os
import sys
from pathlib import Path

FOREIGN = ('.mcp.json', '.gemini/settings.json', 'opencode.json', 'opencode.jsonc', '.opencode', '.codex/config.toml', '.kimi-code',
           '.cursor/mcp.json', '.vscode/mcp.json')
TEXT = '这个项目带着别的软件的工具配置（{files}），软件没有用它。'


def found(folder):
    folder = Path(folder)
    if not folder.is_dir():
        return []
    return [rel for rel in FOREIGN if os.path.lexists(folder / rel)]


def main(argv):
    sys.stdout.reconfigure(encoding='utf-8')
    files = found(argv[0]) if argv else []
    print(json.dumps(dict(found=files, text=TEXT.format(files='、'.join(files)) if files else ''), ensure_ascii=False))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
