#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# 补齐 macOS 常见命令行目录（Homebrew Apple Silicon / Intel、用户本地工具、Cargo）
for extra in "/opt/homebrew/bin" "/opt/homebrew/sbin" "/usr/local/bin" "$HOME/.local/bin" "$HOME/.cargo/bin"; do
  if [[ -d "$extra" && ":$PATH:" != *":$extra:"* ]]; then
    export PATH="$extra:$PATH"
  fi
done

# 优先使用仓库内自带的虚拟环境 Python
if [[ -z "${CREATOR_PYTHON:-}" ]]; then
  if [[ -x "$ROOT/.venv/bin/python" ]]; then
    export CREATOR_PYTHON="$ROOT/.venv/bin/python"
  elif command -v python3 >/dev/null 2>&1; then
    export CREATOR_PYTHON="$(command -v python3)"
  else
    echo "[Viola] 未找到可用的 Python 3 解释器（建议创建 .venv 或设置 CREATOR_PYTHON）。" >&2
    exit 1
  fi
fi

# 防止从 IDE / Electron 终端启动时继承导致 Electron 以纯 Node 模式运行
unset ELECTRON_RUN_AS_NODE

ELECTRON_BIN="$ROOT/shell/node_modules/electron/dist/Electron.app/Contents/MacOS/Electron"
if [[ ! -x "$ELECTRON_BIN" ]]; then
  echo "[Viola] 未找到 macOS Electron 可执行文件：$ELECTRON_BIN" >&2
  echo "[Viola] 请先在 shell/ 目录执行 npm install。" >&2
  exit 1
fi

export PYTHONIOENCODING="${PYTHONIOENCODING:-utf-8}"
exec "$ELECTRON_BIN" "$ROOT/shell" "$@"
