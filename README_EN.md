# Yuanji SLA Benchmark (THVV)

An all-in-one **LLM inference SLA performance benchmarking** and **quality evaluation** toolkit for self-hosted deployments (vLLM / SGLang / TensorRT-LLM) and external API vendors. Supports both OpenAI and Anthropic protocols, built for **zero-friction setup on overseas/global machines** and **direct invocation by LLM/AI Agents**.

> **3-Step Workflow**: (1) One command to set up environment, download datasets, and collect system info → (2) One command to run full-scale benchmarking → (3) Let your LLM / AI Agent automatically invoke the benchmark during model deployment & tuning.

[中文文档](./README.md) ｜ [Agent Skill (`SKILL.md`)](./SKILL.md) ｜ [Perf Guide](./thvv/perf/README.md) ｜ [Eval Guide](./thvv/eval/README.md)

---

## 1. One-Command Setup (Environment + Datasets + Machine Info)

Works out-of-the-box on fresh **overseas** or domestic Linux/macOS machines—even **without `git-lfs` installed**:

```bash
git clone https://github.com/zhaozhang0924/yuanji-sla-benchmark.git && \
cd yuanji-sla-benchmark && \
bash thvv/quickstart.sh setup
```

What this single command does automatically:
1. **Installs Python perf dependencies** (`thvv/perf/requirements.txt`).
2. **Downloads & verifies benchmark datasets** (`1k ~ 512k`, 8 prefix-cache-enabled buckets, ~382 MB). Uses `git lfs pull` if `git-lfs` is available, or automatically falls back to the built-in pure-Python HTTPS Git LFS downloader with SHA256 verification—no `git-lfs` binary or SSH key required.
3. **Pre-caches tokenizers with overseas auto-detection**: Probes `huggingface.co` vs `modelscope.cn` automatically (overseas machines download directly from HuggingFace; override via `REGION=overseas|cn` or `TOKENIZER_SOURCE=hf|modelscope`).
4. **Collects machine & environment info**: Captures OS, CPU, RAM, disk, GPU (`nvidia-smi`), package versions, network region probe, and dataset readiness, printing a summary and saving `thvv/perf/results/env_info.json`.

Useful options:
```bash
bash thvv/quickstart.sh setup --all                  # Include the 1m context bucket (9 buckets, ~698 MB)
bash thvv/quickstart.sh setup --buckets "1k 9k 32k"  # Download only selected buckets
bash thvv/quickstart.sh setup --with-eval            # Also install quality-eval dependencies
bash thvv/quickstart.sh env-info --json              # Inspect/export machine & environment info as JSON
```

---

## 2. One-Command Full-Scale Benchmark

No need to manually edit `.env` files—pass endpoint credentials directly via CLI flags or environment variables (priority: `CLI flags > environment variables > thvv/configs/.env`).

### Quick Smoke Test (Recommended First)

```bash
python3 thvv/cli.py perf bench 1k 20 1 \
  --url "https://your-endpoint/v1/chat/completions" \
  --api-key "YOUR_API_KEY" \
  --model "your-model-name"
```

> For local unauthenticated vLLM / SGLang endpoints, pass `--api-key EMPTY`.

### Full Benchmark Matrix (`1k ~ 512k` × Concurrency Ladder)

```bash
# Option A: CLI flags (recommended)
python3 thvv/cli.py perf bench-all \
  --url "https://your-endpoint/v1/chat/completions" \
  --api-key "YOUR_API_KEY" \
  --model "your-model-name"

# Option B: Environment variables
API_URL="https://your-endpoint/v1/chat/completions" \
API_KEY="YOUR_API_KEY" \
MODEL_NAME="your-model-name" \
bash thvv/quickstart.sh perf bench-all

# Option C: Anthropic protocol
python3 thvv/cli.py perf bench-all \
  --protocol anthropic \
  --url "https://api.anthropic.com/v1/messages" \
  --api-key "sk-ant-xxx" \
  --model "claude-3-5-sonnet-20241022"
```

Common flags: `--buckets "1k 9k 16k 32k 64k 128k 200k"`, `--concurrency "1 8 32"`, `--cooldown 30`, `--sr-min 99`, `--admission-model <canonical_name>`, `--admission-ratio 0.6`, `--client "<label>"`, `--tokenizer <repo>`.

---

## 3. Let Your LLM / AI Agent Run Benchmarks Automatically

Use either the copy-paste prompt below or the standardized [`SKILL.md`](./SKILL.md) so Claude Code, Cursor, Codex, Antigravity, or any deployment agent can run SLA verification directly during deployment.

### Copy-Paste Prompt for Any AI Coding / Deployment Agent

```text
Use https://github.com/zhaozhang0924/yuanji-sla-benchmark to run a standardized SLA performance benchmark against my deployed LLM endpoint:

1. Clone (if not present) and run one-command setup:
   git clone https://github.com/zhaozhang0924/yuanji-sla-benchmark.git && cd yuanji-sla-benchmark
   bash thvv/quickstart.sh setup

2. Run a 1k smoke test first:
   python3 thvv/cli.py perf bench 1k 20 1 \
     --url "<FULL_API_URL e.g. http://127.0.0.1:8000/v1/chat/completions>" \
     --api-key "<API_KEY or EMPTY>" \
     --model "<MODEL_NAME>"
   Verify success_rate == 1.0 in thvv/perf/results/perf-1k-*/perf_summary.json before proceeding.

3. Run the full benchmark matrix:
   python3 thvv/cli.py perf bench-all \
     --url "<FULL_API_URL>" \
     --api-key "<API_KEY or EMPTY>" \
     --model "<MODEL_NAME>"

4. Read thvv/perf/results/_group_*/perf_summary.json and thvv/perf/results/env_info.json, then report:
   - Overall SLA pass/fail, total requests, success rate, and any violated buckets;
   - Summary table by bucket × concurrency (Success Rate, TTFT Avg/P90, Output Rate t/s, Output TPS, Cache Hit Rate);
   - Bottleneck diagnosis and actionable deployment/tuning recommendations;
   - Paths to the generated HTML, Excel, and JSON reports.
```

---

## 4. Outputs & Artifacts

Each completed run outputs under `thvv/perf/results/_group_<ts>/` (or `perf-<bucket>-<ts>/`):
- **`perf_summary.json`** — Machine-readable JSON summary for AI agents & CI pipelines (all metrics + SLA pass/fail + failure reasons).
- **`性能测试报告.html`** — Offline single-file HTML dashboard with 37-column metrics matrix and per-request failure details.
- **`性能测试报告[-<client>].xlsx`** — Delivery Excel workbook with SLA highlight rules.
- **`thvv/perf/results/env_info.json`** — Hardware, OS, GPU, network region, dependency, and dataset readiness snapshot.

---

## 5. Quality Evaluation (Optional)

Also includes 18 quality evaluation benchmarks (`arxivmath`, `gpqa_diamond`, `hle`, `tau2_bench`, `mmlu_pro`, `simple_qa`, `longbench_v2`, `live_code_bench`, `swe_bench`, and 6 multimodal benchmarks). See [`thvv/eval/README.md`](./thvv/eval/README.md).

```bash
bash thvv/quickstart.sh setup --with-eval --skip-datasets --skip-tokenizer
python3 thvv/cli.py eval list
```
