#!/bin/sh
# compose.yaml runs this: packages, sample data, then the web app with live reload.
set -eu
sh docker/dev-install.sh /packages/venv
export PATH="/packages/venv/bin:$PATH"
python docker/dev_seed.py # only when there is nobody yet
# Started without the `shortlist` command, which would read .env
exec uvicorn --factory shortlist_web.app:create_app --host 0.0.0.0 --port 8765 \
  --reload --reload-dir shortlist --reload-dir shortlist_web --reload-include '*.html' --reload-include '*.css' --reload-include '*.js'
