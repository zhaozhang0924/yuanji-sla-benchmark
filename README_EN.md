# Yuanji SLA Benchmark (THVV)

A **Docker-first** LLM inference **SLA performance benchmarking** and **quality evaluation** toolkit for self-hosted inference engines (vLLM / SGLang / TensorRT-LLM) and external API vendors (OpenAI & Anthropic protocols). Built for **one-command overseas deployment** and **automated AI Agent invocation**.

> **3-Step Workflow**: (1) One Docker command to deploy environment, download datasets, and collect machine info → (2) One Docker command for full-scale benchmarking → (3) Give the copy-paste Prompt or `SKILL.md` to your LLM / AI Agent so it benchmarks your deployment automatically.

[中文文档](./README.md) ｜ [Agent Skill (`SKILL.md`)](./SKILL.md) ｜ [Perf Guide](./thvv/perf/README.md) ｜ [Eval Guide](./thvv/eval/README.md)

---

## 1. One Docker Command: Deploy Environment + Download Datasets + Collect Env Info

Only **Docker** is required on the host—no Python setup, no `pip` conflicts, no `git-lfs` needed on the host machine.

### Option A: Clone + Docker Compose (Recommended)

```bash
git clone https://github.com/zhaozhang0924/yuanji-sla-benchmark.git && \
cd yuanji-sla-benchmark && \
docker compose run --rm bench setup
```

### Option B: Zero-Clone Prebuilt Image (GHCR)

```bash
docker run --rm --network host \
  -v "$PWD/datasets:/app/thvv/perf/datasets_clean" \
  -v "$PWD/results:/app/thvv/perf/results" \
  -v "$PWD/cache:/cache" \
  ghcr.io/zhaozhang0924/yuanji-sla-benchmark:latest setup
```

What this single command does automatically:
1. Builds/starts the self-contained `Python 3.11` container with `evalscope[perf]`, `transformers`, `modelscope`, `tiktoken`, `openpyxl`, and `git-lfs` pre-installed (`--network host` enabled so local `127.0.0.1` vLLM/SGLang endpoints work out of the box).
2. Downloads & SHA256-verifies the `1k ~ 512k` prefix-cache benchmark datasets (~382 MB) into the mounted host directory (persisted across runs/rebuilds; uses public HTTPS Git LFS with no SSH key needed).
3. Pre-caches tokenizers with automatic overseas detection (HuggingFace first overseas; ModelScope fallback in mainland China).
4. Collects OS, CPU, RAM, disk, network region, dependency, and dataset info into `thvv/perf/results/env_info.json` on the host.

Useful options:
```bash
docker compose run --rm bench setup --all                  # Full setup: perf (1k~1m) + isolated eval env (evalscope==1.9.0) + core eval datasets
docker compose run --rm bench setup --with-eval            # Add isolated eval env + core eval datasets (keeps perf at 1k~512k)
docker compose run --rm bench setup --buckets "1k 9k 32k"  # Download only specific perf buckets
docker compose run --rm bench env-info --json              # Inspect/export machine, perf & eval info
```

---

## 2. One Docker Command: Full-Scale Benchmark

No need to edit `.env` files—pass endpoint arguments directly on the CLI (`CLI flags > env vars > thvv/configs/.env`).

### Quick 10s Smoke Check (Recommended First)

```bash
docker compose run --rm bench perf bench 1k 20 1 \
  --url "https://your-endpoint/v1/chat/completions" \
  --api-key "YOUR_API_KEY" \
  --model "your-model-name"
```

> For local unauthenticated vLLM / SGLang endpoints, pass `--url "http://127.0.0.1:8000/v1/chat/completions" --api-key "EMPTY"`.

### Full Benchmark Matrix (`1k ~ 512k` × Concurrency Ladder)

```bash
# Foreground (live logs)
docker compose run --rm bench perf bench-all \
  --url "https://your-endpoint/v1/chat/completions" \
  --api-key "YOUR_API_KEY" \
  --model "your-model-name"

# Detached background (for multi-hour runs)
docker compose run -d --name yuanji-bench bench perf bench-all \
  --url "https://your-endpoint/v1/chat/completions" \
  --api-key "YOUR_API_KEY" \
  --model "your-model-name"
docker logs -f yuanji-bench

# Anthropic protocol
docker compose run --rm bench perf bench-all \
  --protocol anthropic \
  --url "https://api.anthropic.com/v1/messages" \
  --api-key "sk-ant-xxx" \
  --model "claude-3-5-sonnet-20241022"
```

Common flags: `--buckets "1k 9k 16k 32k 64k 128k 200k"`, `--concurrency "1 8 32"`, `--cooldown 30`, `--sr-min 99`, `--admission-model <canonical_name>`, `--admission-ratio 0.6`, `--client "<label>"`, `--tokenizer <repo>`.

---

## 3. Let Your LLM / AI Agent Run Benchmarks During Deployment

Use either the copy-paste prompt below or [`SKILL.md`](./SKILL.md) with Claude Code, Cursor, Codex, Antigravity, or any deployment agent.

```text
Use the Dockerized benchmark toolkit https://github.com/zhaozhang0924/yuanji-sla-benchmark to run an SLA performance benchmark against my deployed LLM endpoint:

1. Clone (if not present) and initialize via Docker:
   git clone https://github.com/zhaozhang0924/yuanji-sla-benchmark.git && cd yuanji-sla-benchmark
   docker compose run --rm bench setup

2. Run a 1k smoke test first:
   docker compose run --rm bench perf bench 1k 20 1 \
     --url "<FULL_API_URL e.g. http://127.0.0.1:8000/v1/chat/completions>" \
     --api-key "<API_KEY or EMPTY>" \
     --model "<MODEL_NAME>"
   Verify overall.success_rate == 1.0 in thvv/perf/results/perf-1k-*/perf_summary.json before proceeding.

3. Run the full benchmark matrix:
   docker compose run --rm bench perf bench-all \
     --url "<FULL_API_URL>" \
     --api-key "<API_KEY or EMPTY>" \
     --model "<MODEL_NAME>"

4. Read thvv/perf/results/_group_*/perf_summary.json and thvv/perf/results/env_info.json on the host, then report:
   - Overall SLA verdict (overall.sla_pass), total requests, success rate, and any violated buckets;
   - Summary table by bucket × concurrency (Success Rate, TTFT Avg/P90, Output Rate t/s, Output TPS, Cache Hit Rate);
   - Bottleneck diagnosis and actionable deployment tuning recommendations;
   - Paths to the generated HTML, Excel, and JSON reports.
```

---

## 4. Outputs (Persisted Directly on Host)

All reports are written to `thvv/perf/results/_group_<ts>/` (or `perf-<bucket>-<ts>/`) on the host:
- **`perf_summary.json`** — Machine-readable JSON summary for AI agents & CI pipelines.
- **`性能测试报告.html`** — Offline single-file HTML dashboard with 37-column metrics matrix & per-request failure details.
- **`性能测试报告[-<client>].xlsx`** — Delivery Excel workbook with SLA highlight rules.
- **`thvv/perf/results/env_info.json`** — Machine, network region, dependency, and dataset readiness snapshot.

---

## 5. Optional Quality Evaluation (`eval`) & Bare-Metal Fallback

- **Quality Evaluation (18 datasets)**: Build with `INSTALL_EVAL=1 docker compose build`, then run `docker compose run --rm bench eval list` / `eval bench arxivmath`. See [`thvv/eval/README.md`](./thvv/eval/README.md).
- **Bare-metal (without Docker)**: Still fully supported via `bash thvv/quickstart.sh setup` and `python3 thvv/cli.py perf bench-all ...`.
