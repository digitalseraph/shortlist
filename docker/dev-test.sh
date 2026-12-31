#!/bin/sh
# compose.yaml runs this for `test`: the checks of .github/workflows/ci.yml, with the locked
# packages and the Python of .python-version (GitHub tests the oldest one). It works on a copy, so nothing in the checkout or in the running app's data changes.
# Changes that are not committed yet are tested too.
set -eu
mkdir /tmp/work
# Without the ignored files, such as .env with real keys. An empty repository of its own
# reads .gitignore, because in a git worktree the real one is outside the mounted folder.
git init --quiet /tmp/list
(cd /app && git --git-dir=/tmp/list/.git --work-tree=/app ls-files -z --others --exclude-standard | tar -c --null -T - --ignore-failed-read) | tar -x -C /tmp/work
cd /tmp/work
UV_LINK_MODE=symlink sh docker/dev-install.sh /tmp/venv
export PATH="/tmp/venv/bin:$PATH"
set -x
if [ $# -gt 0 ]; then exec pytest -m "not browser and not live" "$@"; fi
ruff check .
ruff format --check .
mypy shortlist
pytest -m "not browser and not live" --cov=shortlist --cov=shortlist_tui --cov-report=term-missing --cov-fail-under=80
