#!/usr/bin/env bash
# One-time setup when the codespace is created.
set -euo pipefail
cd "$(dirname "$0")/.."

# Tkinter needs the Tk runtime libraries. The Python image normally has them,
# but install them if the import fails.
if ! python -c "import tkinter" 2>/dev/null; then
    sudo apt-get update
    sudo DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends tk tk-dev python3-tk
fi

python -m pip install --upgrade pip
python -m pip install -e ".[dev,web]"

# Quick headless check so a broken build shows up in the creation log.
python -m app --self-test || echo "Self-test reported a problem (see above)."
