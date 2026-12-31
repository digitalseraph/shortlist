#!/bin/sh
# usage: dev-install.sh VENV - installs the versions of uv.lock, and the code in the current folder.
set -eu
export VIRTUAL_ENV="$1"
stamp="$VIRTUAL_ENV/.installed"
now=$(cat pyproject.toml uv.lock | sha256sum; python --version)
[ "$(cat "$stamp" 2>/dev/null)" != "$now" ] || exit 0
echo "Installing packages (only when they change)"
uv venv --quiet --clear "$VIRTUAL_ENV"
# The locked list, without the packages for NVIDIA cards
uv export --quiet --locked --extra dev --no-emit-project --no-hashes > /tmp/locked.txt
grep -vE '^(nvidia-|cuda-|triton)' /tmp/locked.txt > /tmp/packages.txt
uv pip install --quiet --no-deps -r /tmp/packages.txt
uv pip install --quiet --no-deps --editable .
echo "$now" > "$stamp"
