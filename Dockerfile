# ============================================================
# Yuanji SLA Benchmark (THVV) — Performance & Eval Container
# ============================================================
# Build:
#   docker build -t yuanji-sla-benchmark .
#   docker build --build-arg INSTALL_EVAL=1 -t yuanji-sla-benchmark:full .
# ============================================================
FROM python:3.11-slim

ARG INSTALL_EVAL=0
ARG PIP_INDEX_URL=""

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    HF_HOME=/cache/huggingface \
    MODELSCOPE_CACHE=/cache/modelscope \
    TOKENIZERS_PARALLELISM=false

# System utilities needed by perf scripts & dataset management
RUN apt-get update && apt-get install -y --no-install-recommends \
        bash \
        ca-certificates \
        coreutils \
        curl \
        gawk \
        git \
        git-lfs \
        procps \
    && rm -rf /var/lib/apt/lists/* \
    && git lfs install --skip-repo

WORKDIR /app

# 1. Install Python dependencies first for optimal Docker layer caching
COPY thvv/perf/requirements.txt /app/thvv/perf/requirements.txt
COPY thvv/eval/requirements.txt /app/thvv/eval/requirements.txt

RUN if [ -n "$PIP_INDEX_URL" ]; then PIP_ARGS="-i $PIP_INDEX_URL"; else PIP_ARGS=""; fi \
    && pip install $PIP_ARGS -r /app/thvv/perf/requirements.txt \
    && if [ "$INSTALL_EVAL" = "1" ]; then \
         pip install $PIP_ARGS -r /app/thvv/eval/requirements.txt; \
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
