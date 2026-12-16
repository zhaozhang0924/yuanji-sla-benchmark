---
name: yuanji-sla-benchmark
description: Dockerized LLM inference SLA performance benchmarking toolkit (Yuanji SLA Benchmark / THVV). Use when deploying, tuning, or validating an OpenAI-compatible or Anthropic-compatible LLM endpoint (vLLM, SGLang, TensorRT-LLM, or cloud gateway) to run one-command Docker setup, dataset download, smoke test, full-bucket SLA stress testing (1k–512k context × concurrency ladder), and structured JSON/HTML/Excel report analysis.
---

# Yuanji SLA Benchmark — Agent Skill (Docker-First)

Use this skill when a user asks you to benchmark, stress-test, or verify the SLA performance (TTFT, TPOT/ITL, Output TPS, TPM, KV Prefix Cache Hit Rate, Success Rate) of a deployed LLM service or vendor API.

Repository: `https://github.com/zhaozhang0924/yuanji-sla-benchmark`
Prebuilt GHCR image: `ghcr.io/zhaozhang0924/yuanji-sla-benchmark:latest`

---

## Standard Workflow (Docker-First, Follow in Order)

### Step 1: One-Command Docker Setup (Environment + Datasets + Env Info)

Preferred (via Docker Compose, works on any overseas/domestic host with Docker and mounts datasets/results/cache persistently with `--network host`):

```bash
git clone https://github.com/zhaozhang0924/yuanji-sla-benchmark.git
cd yuanji-sla-benchmark
docker compose run --rm bench setup
```

Alternative without cloning (using GHCR prebuilt image):
```bash
docker run --rm --network host \
  -v "$PWD/datasets:/app/thvv/perf/datasets_clean" \
  -v "$PWD/results:/app/thvv/perf/results" \
  -v "$PWD/cache:/cache" \
  ghcr.io/zhaozhang0924/yuanji-sla-benchmark:latest setup
```

- Only need specific perf buckets? Add `--buckets "1k 9k 32k"`.
- Need **both performance benchmarking (1k–1m) and quality evaluation (isolated `evalscope==1.9.0` env + core eval datasets)** installed in one shot? Run `setup --all`.
- If Docker is unavailable on the host (e.g. Vast.ai unprivileged container), fall back to bare-metal `yuanji-bench setup --all` or `bash thvv/quickstart.sh setup --all`.
- Read `thvv/perf/results/env_info.json` (or `./results/env_info.json`) for hardware/network/dataset context.

---

### Step 2: Fast Smoke Verification (Always Run Before Full Load Test)

Verify endpoint reachability, authentication, model name, and streaming output with a 1k smoke test (`20` requests, concurrency `1`):

```bash
docker compose run --rm bench perf bench 1k 20 1 \
  --url "<API_URL>" \
  --api-key "<API_KEY>" \
  --model "<MODEL_NAME>" \
  --protocol openai
```

**Important parameter rules:**
- `--url` MUST be the **full endpoint path**:
  - OpenAI compatible (vLLM / SGLang / TRT-LLM / OpenAI): `http://127.0.0.1:8000/v1/chat/completions` or `https://.../v1/chat/completions`
  - Anthropic compatible: `https://.../v1/messages` (with `--protocol anthropic`)
- Because `docker-compose.yml` uses `network_mode: host`, local host services on `127.0.0.1` are directly reachable from inside the container.
- For local deployments without authentication, pass `--api-key EMPTY`.
- If the model name has a custom suffix or endpoint ID (e.g. `ep-xxx`), pass `--admission-model <canonical_name>` (e.g. `deepseek-v4.1-flash`, `glm-5.4`, `kimi-k3.1-pro`) so SLA admission comparison matches the baseline table.
- Tokenizer is auto-detected from `--model`; override with `--tokenizer <hf_or_ms_repo>` if needed.

Read `thvv/perf/results/perf-1k-<ts>/perf_summary.json` on the host. Only proceed to Step 3 when `overall.success_rate == 1.0` (or after fixing endpoint errors).

---

### Step 3: One-Command Full-Scale Benchmark (`bench-all`)

Run the full bucket × concurrency matrix (default buckets: `1k 9k 16k 32k 64k 128k 200k 512k`; concurrency ladder auto-capped per bucket):

```bash
docker compose run --rm bench perf bench-all \
  --url "<API_URL>" \
  --api-key "<API_KEY>" \
  --model "<MODEL_NAME>" \
  --protocol openai
```

For long-running benchmarks in background:
```bash
docker compose run -d --name yuanji-bench bench perf bench-all \
  --url "<API_URL>" --api-key "<API_KEY>" --model "<MODEL_NAME>"
docker logs -f yuanji-bench
```

Useful optional flags:
- `--buckets "1k 9k 16k 32k 64k 128k 200k"` — match the deployed model's `--max-model-len` (or add `512k` / `1m`).
- `--concurrency "1 8 32 64"` — customize concurrency ladder.
- `--cooldown 30` — seconds between buckets (default `120`).
- `--sr-min 99` — early-stop higher concurrencies in a bucket once success rate drops below threshold.
- `--admission-model <canonical_model>` and `--admission-ratio 0.6` — SLA baseline check.
- `--client "<vendor_or_deployment_tag>"` — label stamped into Excel report filename.

---

### Step 4: Parse Structured Results & Report to User

Every completed run writes three artifacts directly to the host under `thvv/perf/results/_group_<ts>/` (or `thvv/perf/results/perf-<bucket>-<ts>/` for single-bucket):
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
  ]
}
```

### Step 5: Summarize Findings & Tuning Recommendations

Always include in your final report to the user:
1. **Overall Verdict**: `overall.sla_pass`, total requests, success rate, and any violated `(bucket, parallel)` points.
2. **Key Metrics Table**: By bucket × concurrency — `Success Rate`, `TTFT Avg/P90`, `Output Rate (t/s)`, `Output TPS`, `Cache Hit Rate`.
3. **Failure & Bottleneck Diagnosis**:
   - High TTFT or low `cache_hit_ratio` → verify prefix caching (`--enable-prefix-caching` in vLLM / RadixAttention in SGLang) and chunked prefill.
   - HTTP 429 / timeouts at high concurrency → check gateway TPM/RPM limits, `max_num_seqs`, KV cache memory utilization (`--gpu-memory-utilization`), or TP/DP parallelism.
   - Long-context (200k/512k) failures → verify server `--max-model-len` and proxy timeouts.
4. **Artifact Paths**: Exact host paths to `perf_summary.json`, `性能测试报告.html`, `性能测试报告.xlsx`, and `env_info.json`.
