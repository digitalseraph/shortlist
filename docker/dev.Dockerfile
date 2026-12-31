# The image behind compose.yaml, for local development and tests. It holds
# nothing but tools: code and scripts are mounted.
# The Python of .python-version. GitHub tests the oldest supported one.
# Not bookworm: its SQLite 3.40 is too old for the search by similarity (sqlite-vec).
FROM docker.io/library/python:3.14-slim-trixie AS dev
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates git
COPY --from=ghcr.io/astral-sh/uv:0.14 /uv /usr/local/bin/uv
# UV_TORCH_BACKEND: without it the packages include gigabytes for NVIDIA cards
ENV HOME=/tmp/home UV_CACHE_DIR=/packages/cache UV_TORCH_BACKEND=cpu UV_PYTHON_DOWNLOADS=never PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
