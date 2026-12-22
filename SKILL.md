---
name: yuanji-sla-benchmark
description: Direct-CLI LLM inference SLA performance benchmarking & quality evaluation toolkit (Yuanji SLA Benchmark / THVV) with isolated dual virtual environments (no Docker required). Use when deploying, tuning, or validating an OpenAI-compatible or Anthropic-compatible LLM endpoint (SGLang, vLLM, TensorRT-LLM, or cloud gateway) to run one-command setup, dataset download, smoke test, full-bucket SLA stress testing (1k–512k/1m × concurrency ladder), quality evaluation, structured JSON report analysis, and clean one-command uninstall.
---

# Yuanji SLA Benchmark — Agent Skill

Use this skill when a user asks you to benchmark, stress-test, evaluate quality, or verify the SLA performance (TTFT, TPOT/ITL, Output TPS, TPM, KV Prefix Cache Hit Rate, Success Rate) of a deployed LLM service or vendor API.

Repository: `https://github.com/zhaozhang0924/yuanji-sla-benchmark`

---

## Standard Workflow (Direct CLI, No Docker Needed)

### Step 1: Clone & One-Command Full Setup (`setup --all`)

Works natively on Vast.ai / RunPod / Kubernetes GPU containers, VMs, and bare-metal servers without touching host or SGLang/vLLM Python packages:

```bash
GIT_LFS_SKIP_SMUDGE=1 git clone https://github.com/zhaozhang0924/yuanji-sla-benchmark.git
cd yuanji-sla-benchmark
bash thvv/quickstart.sh setup --all
```

What `setup --all` does:
- Auto-detects China (`cn`) vs overseas network latency: in China, automatically switches to the fastest domestic PyPI mirror (Aliyun/TUNA/Tencent) and routes tokenizer, eval datasets, and SWE-smith through **ModelScope** first (passing local cached tokenizer paths to `evalscope`).
- Creates isolated `.venv` for `perf` (`evalscope[perf]`) and isolated `.venv-eval` for `eval` (pinned `evalscope==1.9.0`).
- Installs global commands `yuanji-bench` and `yuanji-bench-bg`.
- Downloads & verifies all 9 perf datasets (`1k ~ 1m`, multi-threaded, supports `--ms-dataset-repo` / `--base-url`) and pre-caches the 6 default quality eval datasets (`arxivmath`, `aime25`, `mmlu_pro`, `gpqa_diamond`, `hle`, `longbench_v2`).
- Pre-caches tokenizer (`zai-org/GLM-4.6`) with ModelScope / HuggingFace auto-selection.
- Writes machine, GPU, network, and dataset snapshot to `thvv/perf/results/env_info.json`.

> Need perf-only (faster, skips `eval` and `1m` bucket)? Run `bash thvv/quickstart.sh setup`.

---

### Step 2: Fast Smoke Verification (Always Run Before Full Load Test)

```bash
yuanji-bench perf bench 1k 20 1 \
  --url "<API_URL>" \
  --api-key "<API_KEY>" \
  --model "<MODEL_NAME>" \
  --protocol openai
```

**Important parameter rules:**
- `--url` MUST be the **full endpoint path**:
  - OpenAI compatible (SGLang / vLLM / TRT-LLM / OpenAI): `http://127.0.0.1:18000/v1/chat/completions` or `https://.../v1/chat/completions`
  - Anthropic compatible: `https://.../v1/messages` (with `--protocol anthropic`)
- For local deployments without authentication, pass `--api-key EMPTY`.
- If the model name has a custom suffix or endpoint ID (e.g. `ep-xxx`), pass `--admission-model <canonical_name>` (e.g. `deepseek-v4.1-flash`, `glm-5.4`, `kimi-k3.1-pro`) so SLA admission comparison matches the baseline table.
- Tokenizer is auto-detected from `--model`; override with `--tokenizer <hf_or_ms_repo>` if needed.

Read `thvv/perf/results/perf-1k-<ts>/perf_summary.json`. Only proceed to Step 3 when `overall.success_rate == 1.0`.

---

### Step 3: One-Command Full-Scale Benchmark (Foreground or Background)

```bash
# Foreground
yuanji-bench perf bench-all \
  --url "<API_URL>" \
  --api-key "<API_KEY>" \
  --model "<MODEL_NAME>"

# Detached background (recommended for multi-hour runs; survives SSH disconnect)
yuanji-bench-bg start perf bench-all \
  --url "<API_URL>" \
  --api-key "<API_KEY>" \
  --model "<MODEL_NAME>"

yuanji-bench-bg status      # Inspect running/exited jobs & log paths
yuanji-bench-bg logs        # Tail latest job log
yuanji-bench-bg stop        # Stop latest job (stop-all stops all jobs)
```

Useful optional flags:
- `--buckets "1k 9k 16k 32k 64k 128k 200k"` — match the deployed model's `--max-model-len` (or add `512k` / `1m`).
- `--concurrency "1 8 32 64"` — customize concurrency ladder.
- `--cooldown 30` — seconds between buckets (default `120`).
- `--sr-min 99` — early-stop higher concurrencies in a bucket once success rate drops below threshold.
- `--admission-model <canonical_model>` and `--admission-ratio 0.6` — SLA baseline check.
- `--client "<vendor_or_deployment_tag>"` — label stamped into Excel report filename.
- **Revenue / breakeven discount flags** (when provided, automatically adds `收益参数`/`收益矩阵`/`收益明细` live-formula sheets to Excel, a revenue matrix section to HTML, and `revenue` to `perf_summary.json`):
  - `--monthly-cost 50000` (CNY/node·month) or `--gpu-hourly-usd 6 --usd-cny-rate 6.69`
  - `--gpu-count 8 --machine-name <name> --input-price 8 --cache-hit-price 2 --output-price 28`
  - Standalone post-hoc calculation: `yuanji-bench revenue --run-dir <dir> --monthly-cost 50000 --input-price 8 --cache-hit-price 2 --output-price 28`

Optional **multi-turn high-KV-hit (>90%) scenario presets** (defined in `thvv/perf/scenarios.json`, datasets auto-built on demand; writes `scenario_check.json` with `kv_hit_pass`):
```bash
yuanji-bench perf scenarios
yuanji-bench perf chat  --url "<API_URL>" --api-key "<API_KEY>" --model "<MODEL_NAME>"   # C0=10k, Δ=256, out=384, T=12
yuanji-bench perf code  --url "<API_URL>" --api-key "<API_KEY>" --model "<MODEL_NAME>"   # C0=128k, Δ=1600, out=512, T=12
yuanji-bench perf agent --url "<API_URL>" --api-key "<API_KEY>" --model "<MODEL_NAME>"   # C0=60k, Δ=1024, out=1280, T=12
# Direct raw SWE-smith-trajectories replay (no Docker)
yuanji-bench perf bench-swe 20 4 --url "<API_URL>" --api-key "<API_KEY>" --model "<MODEL_NAME>" --swe-split xml --max-turns 10 --max-tokens 1024
```

Optional quality evaluation (runs automatically in isolated `.venv-eval` with `evalscope==1.9.0`):
```bash
yuanji-bench eval list
yuanji-bench-bg start eval bench arxivmath,gpqa_diamond \
  --url "<API_URL>" --api-key "<API_KEY>" --model "<MODEL_NAME>" \
  --limit 30 --repeats 1 --eval_batch_size 10
```

---

### Step 4: Parse Structured Results & Report to User

Every completed perf run writes three artifacts under `thvv/perf/results/_group_<ts>/` (or `thvv/perf/results/perf-<bucket>-<ts>/`):
1. **`perf_summary.json`** — **Read this file directly** for programmatic analysis!
2. **`性能测试报告.html`** — Offline single-file human-readable dashboard (with per-request failure details).
3. **`性能测试报告[-<client>].xlsx`** — Full delivery Excel report.

`perf_summary.json` schema:
```json
{
  "model": "...",
  "admission_model": "...",
  "admission_ratio": "60%",
  "overall": {
    "total_groups": 24,
    "total_requests": 3200,
    "success_requests": 3200,
    "failed_requests": 0,
    "success_rate": 1.0,
    "sla_pass": true,
    "sla_failed_groups": 0,
    "failure_reasons": {}
  },
  "results": [
    {
      "bucket": "1k",
      "parallel": 1,
      "success_rate": 1.0,
      "ttft_avg_s": 0.35,
      "ttft_p50_s": 0.32,
      "ttft_p90_s": 0.48,
      "rate_avg_tps": 85.2,
      "itl_p50_s": 0.011,
      "output_tps": 85.2,
      "output_tpm": 5112.0,
      "cache_hit_ratio": 0.33,
      "sla_pass": true,
      "sla_violations": [],
      "failure_reasons": {}
    }
  ],
  "revenue": {
    "model": "glm-5.3",
    "machine_name": "B300",
    "derived": {
      "monthly_cost_wan": 5.0,
      "rev_per_req_official_cny": 0.1094,
      "full_load_monthly_rev_wan": 271.2
    },
    "breakeven_discount_by_load": {"20%": 0.92, "30%": 0.61, "50%": 0.37},
    "breakeven_load_by_discount": {"3折": 0.061, "5折": 0.037},
    "profit_matrix_wan": {"3折": {"30%": 19.4, "50%": 35.7}}
  }
}
```

When reporting back to the user, always include:
1. **Overall Verdict**: `overall.sla_pass`, total requests, success rate, and any violated `(bucket, parallel)` points.
2. **Key Metrics Table**: By bucket × concurrency — `Success Rate`, `TTFT Avg/P90`, `Output Rate (t/s)`, `Output TPS`, `Cache Hit Rate`.
3. **Revenue & Breakeven Summary** (when `revenue` is present in `perf_summary.json`): monthly cost, single-request official revenue, full-load monthly revenue, breakeven discounts at 30%/50% load, and key profit matrix highlights.
4. **Failure & Bottleneck Diagnosis**:
   - High TTFT or low `cache_hit_ratio` → verify prefix caching (`--enable-prefix-caching` in vLLM / RadixAttention in SGLang) and chunked prefill.
   - HTTP 429 / timeouts at high concurrency → check gateway TPM/RPM limits, `max_num_seqs`, KV cache memory utilization, or TP/DP parallelism.
   - Long-context (200k/512k) failures → verify server `--max-model-len` and proxy timeouts.
5. **Artifact Paths**: Exact paths to `perf_summary.json`, `性能测试报告.html`, `性能测试报告.xlsx`, and `env_info.json`.

---

### Step 5: One-Command Uninstall / Cleanup (When Requested)

```bash
yuanji-bench uninstall           # Stops all background jobs, removes global commands & isolated venvs (keeps reports)
yuanji-bench uninstall --purge   # Also removes downloaded datasets, reports, logs, and configs/.env
```
