# Yuanji SLA Benchmark (THVV)

An all-in-one **LLM inference SLA performance benchmarking** and **quality evaluation** toolkit for self-hosted inference engines (SGLang / vLLM / TensorRT-LLM) and external API vendors (OpenAI & Anthropic protocols).

Built with a **direct CLI + isolated dual-venv** architecture (**no Docker required**—works natively on Vast.ai / RunPod / Kubernetes GPU containers as well as bare-metal/VM hosts without touching host or SGLang/vLLM Python packages).

> **4-Step Lifecycle**:
> 1. **One-Command Full Setup**: `bash thvv/quickstart.sh setup --all` (isolated `perf` + `eval` venvs, global commands, all perf & eval datasets, tokenizer, machine/GPU env snapshot)
> 2. **One-Command Benchmark / Eval**: Foreground (`yuanji-bench`) or detached background (`yuanji-bench-bg start`, survives SSH disconnect)
> 3. **LLM / AI Agent Integration**: Copy-paste prompt or standardized [`SKILL.md`](./SKILL.md)
> 4. **One-Command Uninstall**: `yuanji-bench uninstall [--purge]` stops all background jobs and cleanly removes services & virtual environments

[中文文档](./README.md) ｜ [Agent Skill (`SKILL.md`)](./SKILL.md) ｜ [Perf Guide](./thvv/perf/README.md) ｜ [Eval Guide](./thvv/eval/README.md)

---

## ⚡ Quick One-Click Copy Prompts (For LLM / AI Agents)

Copy-paste either prompt below into Claude Code, Cursor, Codex, Antigravity, or any deployment agent (auto-detects China vs overseas network and uses ModelScope + domestic PyPI mirrors automatically in China):

### A. Fast Scenario Prompt (`chat` / `code` / `agent`, KV > 90%)

```text
Use https://github.com/zhaozhang0924/yuanji-sla-benchmark to run fast multi-turn high-cache-hit (KV > 90%) scenario benchmarks against my LLM endpoint:

1. Clone (skipping Git LFS smudge) and set up the isolated perf environment (no Docker required; auto-uses ModelScope & domestic PyPI mirrors in China):
   GIT_LFS_SKIP_SMUDGE=1 git clone https://github.com/zhaozhang0924/yuanji-sla-benchmark.git && cd yuanji-sla-benchmark
   bash thvv/quickstart.sh setup

2. (Optional) Register SKILL.md for future runs:
   mkdir -p ~/.claude/skills/yuanji-sla-benchmark && cp SKILL.md ~/.claude/skills/yuanji-sla-benchmark/SKILL.md

3. Auto-build datasets and run the pre-configured scenario benchmarks (chat / code / agent):
   yuanji-bench perf chat  --url "<FULL_API_URL>" --api-key "<API_KEY or EMPTY>" --model "<MODEL_NAME>"
   yuanji-bench perf code  --url "<FULL_API_URL>" --api-key "<API_KEY or EMPTY>" --model "<MODEL_NAME>"
   yuanji-bench perf agent --url "<FULL_API_URL>" --api-key "<API_KEY or EMPTY>" --model "<MODEL_NAME>"

4. Read perf_summary.json and scenario_check.json under each thvv/perf/results/perf-scenario-<scene>-*/ directory and report success rate, TTFT Avg/P90, Output Rate (t/s), Output TPS, actual_kv_hit, kv_hit_pass (>=90%), tuning tips if below 90%, and report paths.
```

### B. Full Matrix Prompt (`1k ~ 512k`)

```text
Use https://github.com/zhaozhang0924/yuanji-sla-benchmark to run an SLA performance benchmark against my deployed LLM endpoint:

1. Clone (if not present) and run full isolated setup (perf + eval + datasets + env info; auto-uses ModelScope & domestic PyPI mirrors in China):
   GIT_LFS_SKIP_SMUDGE=1 git clone https://github.com/zhaozhang0924/yuanji-sla-benchmark.git && cd yuanji-sla-benchmark
   bash thvv/quickstart.sh setup --all

2. Run a 1k smoke test first:
   yuanji-bench perf bench 1k 20 1 \
     --url "<FULL_API_URL e.g. http://127.0.0.1:18000/v1/chat/completions>" \
     --api-key "<API_KEY or EMPTY>" \
     --model "<MODEL_NAME>"
   Verify overall.success_rate == 1.0 in thvv/perf/results/perf-1k-*/perf_summary.json before proceeding.

3. Run the full benchmark matrix:
   yuanji-bench perf bench-all \
     --url "<FULL_API_URL>" \
     --api-key "<API_KEY or EMPTY>" \
     --model "<MODEL_NAME>"

4. Read thvv/perf/results/_group_*/perf_summary.json and thvv/perf/results/env_info.json, then report:
   - Overall SLA pass/fail (overall.sla_pass), total requests, success rate, and any violated buckets;
   - Summary table by bucket × concurrency (Success Rate, TTFT Avg/P90, Output Rate t/s, Output TPS, Cache Hit Rate);
   - Bottleneck diagnosis and actionable deployment tuning recommendations;
   - Paths to the generated HTML, Excel, and JSON reports.
```

---

## 1. One-Command Setup (Environment + All Datasets + Machine Info)

Works out-of-the-box on overseas and domestic hosts (even without `git-lfs` installed; auto-selects fastest PyPI mirror and ModelScope in China):

```bash
GIT_LFS_SKIP_SMUDGE=1 git clone https://github.com/zhaozhang0924/yuanji-sla-benchmark.git && \
cd yuanji-sla-benchmark && \
bash thvv/quickstart.sh setup --all
```

> Need perf-only (without quality eval and the `1m` bucket)? Run `bash thvv/quickstart.sh setup`. On China/domestic hosts, force ModelScope/domestic mirrors anytime via `--region cn` (and optionally `--ms-dataset-repo <owner/repo>` or `--base-url <URL>` for perf datasets).

What `setup --all` automates:
1. Creates isolated `.venv` for `perf` (`evalscope[perf]`, `transformers`, `modelscope`, `tiktoken`, `openpyxl`) and registers global commands `yuanji-bench` and `yuanji-bench-bg`.
2. Creates isolated `.venv-eval` for `eval` (pinned `evalscope==1.9.0`, `pycocoevalcap`, etc.)—zero version conflict with `perf` or host SGLang/vLLM.
3. Downloads & SHA256-verifies all 9 perf datasets (`1k ~ 1m`, 698 MB) via `git-lfs` or built-in pure-Python HTTPS Git LFS client, plus pre-caches the 6 default quality evaluation datasets (`ArXiv-Math`, `AIME-2025`, `MMLU-Pro`, `GPQA-Diamond`, `Humanity's-Last-Exam / HLE`, `LongBench-v2`, ~712 MB total) with automatic HuggingFace / ModelScope fallback (additional datasets can be pre-fetched on demand via `--eval-datasets`).
4. Pre-caches the default tokenizer (`zai-org/GLM-4.6`) with overseas auto-detection.
5. Captures OS, CPU, RAM, disk, GPU (`nvidia-smi`), network region latencies, and dataset readiness into `thvv/perf/results/env_info.json`.

---

## 2. One-Command Full Benchmark & Quality Eval

Run from any directory via `yuanji-bench` (foreground) or `yuanji-bench-bg` (detached background). Priority: `CLI flags > environment variables > thvv/configs/.env`.

### Quick 10s Smoke Check

```bash
yuanji-bench perf bench 1k 20 1 \
  --url "http://127.0.0.1:18000/v1/chat/completions" \
  --api-key "EMPTY" \
  --model "your-model-name"
```

### Full-Scale Performance Benchmark (`1k ~ 512k` × Concurrency Ladder)

```bash
# Background (recommended for long runs; survives SSH disconnect)
yuanji-bench-bg start perf bench-all \
  --url "http://127.0.0.1:18000/v1/chat/completions" \
  --api-key "EMPTY" \
  --model "your-model-name"

yuanji-bench-bg status     # List jobs, PIDs, states, and log paths
yuanji-bench-bg logs       # Tail latest job log
yuanji-bench-bg stop       # Stop latest job (stop-all stops every job)

# Foreground
yuanji-bench perf bench-all \
  --url "https://your-endpoint/v1/chat/completions" \
  --api-key "YOUR_API_KEY" \
  --model "your-model-name"
```

### Scenario-Based Multi-Turn Benchmarks (`chat` / `code` / `agent`, KV > 90%)

Pre-configured multi-turn workload presets defined in [`thvv/perf/scenarios.json`](./thvv/perf/scenarios.json) using **4 shared 128-token-aligned base prefixes (`C0`) + `warmup_num=8` + globally unique per-turn deltas (`Δ`)** so KV cache hit rate stays **>90%** (verified automatically into `scenario_check.json`):

| Scenario | Corpus | Shared `C0` | Turn `Δ` | `max_tokens` | Turns | Default `N/P` | Est. KV (Warm) | Est. KV (Cold) |
|---|---|---:|---:|---:|---:|:---:|---:|---:|
| **`chat`** | `datasets_clean` (ZH) | `10,240` | `256` | `384` | `12` | `20 / 8` | **`95.66%`** | `89.57%` |
| **`code`** | `SWE-smith-trajectories` | `131,072` | `1,600` | `512` | `12` | `16 / 4` | **`98.57%`** | **`91.00%`** |
| **`agent`** | `SWE-smith-trajectories` | `61,440` | `1,024` | `1,280` | `12` | `16 / 4` | **`97.08%`** | **`90.26%`** |

```bash
yuanji-bench perf scenarios
yuanji-bench perf chat  --url "http://127.0.0.1:18000/v1/chat/completions" --api-key "EMPTY" --model "your-model-name"
yuanji-bench perf code  --url "http://127.0.0.1:18000/v1/chat/completions" --api-key "EMPTY" --model "your-model-name"
yuanji-bench perf agent --url "http://127.0.0.1:18000/v1/chat/completions" --api-key "EMPTY" --model "your-model-name"

# Direct raw SWE-smith-trajectories replay (no Docker)
yuanji-bench perf bench-swe 20 4 --url ... --api-key ... --model ... --swe-split xml --max-turns 10 --max-tokens 1024
```

### Quality Evaluation (18 Datasets, Isolated `evalscope==1.9.0`)

```bash
yuanji-bench eval list
yuanji-bench-bg start eval bench arxivmath,gpqa_diamond \
  --url "http://127.0.0.1:18000/v1/chat/completions" \
  --api-key "EMPTY" \
  --model "your-model-name" \
  --limit 30 --repeats 1 --eval_batch_size 10
```

### Automatic Breakeven Discount & Revenue Matrix

Pass `--monthly-cost` (CNY/node·month, e.g. `50000`) or `--gpu-hourly-usd` + `--usd-cny-rate` together with token pricing (`--input-price`, `--cache-hit-price`, `--output-price`) to automatically embed a **3-sheet live-formula revenue matrix** (`收益参数` / `收益矩阵` / `收益明细`) into `性能测试报告.xlsx`, a heatmap section into `性能测试报告.html`, and a `revenue` block into `perf_summary.json`:

```bash
# Attach directly to a benchmark run
yuanji-bench perf bench-all \
  --url "http://127.0.0.1:18000/v1/chat/completions" --api-key "EMPTY" --model "glm-5.3" \
  --monthly-cost 50000 --gpu-count 8 --input-price 8 --cache-hit-price 2 --output-price 28

# Or run standalone on an existing benchmark directory
yuanji-bench revenue --run-dir thvv/perf/results/_group_<ts> \
  --model glm-5.3 --monthly-cost 50000 --input-price 8 --cache-hit-price 2 --output-price 28
```

---

## 3. Let Your LLM / AI Agent Run Benchmarks Automatically

- **One-click copy prompts**: placed at the top in [⚡ Quick One-Click Copy Prompts](#-quick-one-click-copy-prompts-for-llm--ai-agents).
- **Standard Agent Skill**: load [`SKILL.md`](./SKILL.md) into Claude Code, Cursor, Codex, Antigravity, or any deployment agent.

---

## 4. One-Command Uninstall

```bash
# Stop all background benchmark/eval processes, remove global commands and isolated venvs (preserves reports)
yuanji-bench uninstall

# Full purge: also removes downloaded perf/eval dataset caches, reports, logs, and configs/.env
yuanji-bench uninstall --purge

# Full purge + delete the entire repository directory
yuanji-bench uninstall --remove-repo
```

---

## 5. Outputs & Artifacts

- **`perf_summary.json`** — Machine-readable JSON summary for AI agents & CI pipelines.
- **`性能测试报告.html`** — Offline single-file HTML dashboard (37-column metrics + per-request failure details).
- **`性能测试报告[-<client>].xlsx`** — Delivery Excel workbook with SLA highlight rules.
- **`thvv/perf/results/env_info.json`** — Hardware, GPU, network region, perf/eval env, and dataset readiness snapshot.
