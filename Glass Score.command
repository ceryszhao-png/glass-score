#!/bin/bash
# Double-click on macOS, or supply the same arguments as glass_score.py.
set -eu
cd "$(dirname "$0")"
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
if [ -x .venv/bin/python ]; then
    exec .venv/bin/python glass_score.py "$@"
elif command -v uv >/dev/null 2>&1; then
    exec uv run --no-project --python 3.12 --with-requirements requirements.txt python glass_score.py "$@"
else
    echo "请先按 README 安装 uv 或配置 .venv。See README for setup."
    exit 1
fi
