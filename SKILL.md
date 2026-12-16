---
name: yuanji-sla-benchmark
description: Automated LLM inference performance & SLA benchmarking toolkit (Yuanji SLA Benchmark / THVV). Use when deploying, tuning, or validating an OpenAI-compatible or Anthropic-compatible LLM endpoint (vLLM, SGLang, TensorRT-LLM, or cloud gateway) to run one-command environment setup, dataset download, smoke test, full-bucket SLA stress testing (1k–512k context × concurrency ladder), and structured JSON/HTML/Excel report analysis.
---

# Yuanji SLA Benchmark — Agent Skill

Use this skill when a user asks you to benchmark, stress-test, or verify the SLA performance (TTFT, TPOT/ITL, Output TPS, TPM, KV Prefix Cache Hit Rate, Success Rate) of a deployed LLM service or vendor API.

Repository: `https://github.com/zhaozhang0924/yuanji-sla-benchmark`

---

## Standard Workflow (Follow in Order)

### Step 1: Clone & One-Command Setup (Works on Overseas & Domestic Machines)

If the repository is not yet cloned locally:

```bash
git clone https://github.com/zhaozhang0924/yuanji-sla-benchmark.git
cd yuanji-sla-benchmark
```

Run one-command initialization (installs Python deps, downloads 1k–512k datasets via built-in Git LFS client even without `git-lfs`, pre-caches tokenizer auto-selecting HuggingFace overseas / ModelScope in China, and writes machine + network info to `thvv/perf/results/env_info.json`):

```bash
bash thvv/quickstart.sh setup
```

- Only need a subset of buckets (e.g. quick validation)? Pass `--buckets "1k 9k 32k"`.
- Need the 1M-token bucket too? Pass `--all`.
- Read `thvv/perf/results/env_info.json` if you need hardware/OS/GPU/network context for your final report.

---

### Step 2: Fast Smoke Verification (Always Do Before Full Load Test)

Before launching a multi-hour full benchmark, verify endpoint reachability, auth, model name, and streaming output with a quick 1k smoke test (`20` requests, concurrency `1`):

```bash
python3 thvv/cli.py perf bench 1k 20 1 \
  --url "<API_URL>" \
  --api-key "<API_KEY>" \
  --model "<MODEL_NAME>" \
  --protocol openai
```

**Important parameter rules:**
- `--url` MUST be the **full endpoint path**:
  - OpenAI compatible (vLLM / SGLang / TRT-LLM / OpenAI): `http://<host>:<port>/v1/chat/completions` or `https://.../v1/chat/completions`
  - Anthropic compatible: `https://.../v1/messages` (with `--protocol anthropic`)
- For local deployments without authentication (e.g. local vLLM / SGLang), pass `--api-key EMPTY`.
- If the model name has a custom suffix or endpoint ID (e.g. `ep-xxx`), pass `--admission-model <canonical_name>` (e.g. `deepseek-v4.1-flash`, `glm-5.4`, `kimi-k3.1-pro`) so SLA admission comparison matches the baseline table.
- Tokenizer is auto-detected from `--model`; override with `--tokenizer <hf_or_ms_repo>` if needed.

Inspect the smoke output JSON (`thvv/perf/results/perf-1k-<ts>/perf_summary.json`). Only proceed to Step 3 if `success_rate == 1.0` (or after resolving connection/auth/model errors).

---

### Step 3: One-Command Full-Scale Benchmark (`bench-all`)

Run the full bucket × concurrency matrix (default buckets: `1k 9k 16k 32k 64k 128k 200k 512k`; concurrency ladder auto-capped per bucket):

```bash
python3 thvv/cli.py perf bench-all \
  --url "<API_URL>" \
  --api-key "<API_KEY>" \
  --model "<MODEL_NAME>" \
  --protocol openai
```

Useful optional flags:
- `--buckets "1k 9k 16k 32k 64k 128k 200k"` — customize context length buckets (add `512k` or `1m` if supported by the model's `max_model_len`).
- `--concurrency "1 8 32 64"` — customize concurrency ladder.
- `--cooldown 30` — seconds to sleep between buckets (default `120`; can lower for local testing).
- `--sr-min 99` — early-stop higher concurrencies in a bucket once success rate drops below threshold (default `0` = disabled).
- `--admission-model <canonical_model>` and `--admission-ratio 0.6` — SLA admission baseline check.
- `--client "<vendor_or_deployment_tag>"` — label stamped into the Excel report filename.

---

### Step 4: Parse Structured Results & Report to User

Every completed run writes three artifacts under `thvv/perf/results/_group_<ts>/` (or `thvv/perf/results/perf-<bucket>-<ts>/` for single-bucket):
1. **`perf_summary.json`** — **Read this file directly** for programmatic analysis!
2. **`性能测试报告.html`** — Offline single-file human-readable dashboard (with per-request failure details).
3. **`性能测试报告[-<client>].xlsx`** — Full 45-column Excel delivery report.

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
  ]
}
```

### Step 5: Summarize Findings & Tuning Recommendations

When reporting back to the user, always include:
1. **Overall Verdict**: `sla_pass`, total requests, success rate, and any failed/violated `(bucket, parallel)` points.
2. **Key Metrics Table**: By bucket & concurrency — `Success Rate`, `TTFT Avg/P90`, `Output Rate (t/s)`, `Output TPS`, `Cache Hit Rate`.
3. **Failure & Bottleneck Diagnosis**:
   - High TTFT or low `cache_hit_ratio` → check prefix caching (`--enable-prefix-caching` in vLLM / RadixAttention in SGLang) and chunked prefill settings.
   - HTTP 429 / timeouts at high concurrency → check gateway TPM/RPM limits, `max_num_seqs`, KV cache memory utilization (`--gpu-memory-utilization`), or tensor parallelism.
   - Long-context (200k/512k) failures → verify server `--max-model-len` and client/proxy read timeouts.
4. **Artifact Paths**: Exact paths to `perf_summary.json`, `性能测试报告.html`, `性能测试报告.xlsx`, and `env_info.json`.
