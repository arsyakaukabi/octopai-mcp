#!/bin/sh
# Installs octopai-mcp on macOS or Linux. Run: sh install.sh
set -e
cd "$(dirname "$0")"

if ! command -v uv >/dev/null 2>&1; then
    printf 'This needs uv, a Python installer from https://docs.astral.sh/uv/. Install it now? [Y/n] '
    read -r answer
    case "$answer" in
        ""|y|Y|yes) ;;
        *) echo "Install uv, then run this again."; exit 1 ;;
    esac
    curl -LsSf https://astral.sh/uv/install.sh | sh
    PATH="$HOME/.local/bin:$PATH"
    export PATH
    command -v uv >/dev/null 2>&1 || { echo "uv was not found. Open a new terminal and run this again."; exit 1; }
fi

echo "Installing..."
uv sync --no-dev --quiet
exec uv run --no-sync octopai-setup
