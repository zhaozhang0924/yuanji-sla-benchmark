# ============================================================
# Yuanji SLA Benchmark (THVV) — Performance & Eval Container
# ============================================================
# Build:
#   docker compose build
#   PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple docker compose build
#   INSTALL_EVAL=1 docker compose build
# ============================================================
FROM python:3.11-slim

ARG INSTALL_EVAL=0
ARG PIP_INDEX_URL=""
ARG APT_MIRROR=""

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    HF_HOME=/cache/huggingface \
    MODELSCOPE_CACHE=/cache/modelscope \
    TOKENIZERS_PARALLELISM=false

# python:3.11-slim already ships bash/awk/sed/sort/stdbuf/du/head/tr/find/tee/ln/ca-certificates,
# and fetch_datasets.py downloads Git LFS datasets via pure-Python HTTPS (no git/git-lfs needed).
# Only invoke apt-get when INSTALL_EVAL=1 (some eval datasets need git).
RUN if [ "$INSTALL_EVAL" = "1" ]; then \
      if [ -n "$APT_MIRROR" ]; then \
        sed -i "s|deb.debian.org|${APT_MIRROR}|g" /etc/apt/sources.list.d/debian.sources 2>/dev/null || true; \
      fi; \
      apt-get update && apt-get install -y --no-install-recommends git curl \
      && rm -rf /var/lib/apt/lists/*; \
    fi

WORKDIR /app

# 1. Install Python dependencies first for optimal Docker layer caching
COPY thvv/perf/requirements.txt /app/thvv/perf/requirements.txt
COPY thvv/eval/requirements.txt /app/thvv/eval/requirements.txt

RUN if [ -n "$PIP_INDEX_URL" ]; then PIP_ARGS="-i $PIP_INDEX_URL"; else PIP_ARGS=""; fi \
    && pip install $PIP_ARGS -r /app/thvv/perf/requirements.txt \
    && if [ "$INSTALL_EVAL" = "1" ]; then \
         python3 -m venv /opt/venvs/eval \
         && /opt/venvs/eval/bin/pip install $PIP_ARGS -r /app/thvv/eval/requirements.txt; \
       fi

# 2. Copy toolkit source
COPY thvv/ /app/thvv/
COPY README.md README_EN.md SKILL.md /app/

# 3. Preserve LFS pointer manifests in a backup directory so mounting an empty
#    host directory onto /app/thvv/perf/datasets_clean still lets `setup` download
#    datasets cleanly without needing a host git clone.
RUN mkdir -p /app/thvv/perf/datasets_pointers /cache/huggingface /cache/modelscope /app/thvv/perf/results \
    && cp -f /app/thvv/perf/datasets_clean/perf_zh_*.jsonl /app/thvv/perf/datasets_pointers/ 2>/dev/null || true \
    && chmod +x /app/thvv/quickstart.sh /app/thvv/perf/run.sh /app/thvv/eval/run.sh /app/thvv/cli.py

ENTRYPOINT ["python3", "/app/thvv/cli.py"]
CMD ["--help"]
