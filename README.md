# Yuanji SLA Benchmark (THVV)

基于 **Docker 一键部署**的大模型推理 **SLA 性能压测**与**效果评测**工具集，适用于自建推理引擎（vLLM / SGLang / TensorRT-LLM）与外部 API 供应商（支持 OpenAI / Anthropic 双协议）。专为**海外/国内新机器拿机即测**和 **AI Agent 自动化调用**设计。

> **核心三步**：① 一条 Docker 命令完成环境部署 + 下载数据集 + 采集环境信息 → ② 一条 Docker 命令全量压测 → ③ 直接把 Prompt / `SKILL.md` 交给你的大模型，在部署过程中自动完成性能评测与 SLA 诊断。

[English README](./README_EN.md) ｜ [Agent Skill (`SKILL.md`)](./SKILL.md) ｜ [性能压测详细文档](./thvv/perf/README.md) ｜ [效果评测详细文档](./thvv/eval/README.md)

---

## 一、一条 Docker 命令：部署环境 + 下载数据集 + 采集环境信息

只需机器装有 **Docker**（无需配宿主机 Python、无需装 `pip` / `git-lfs`、不污染宿主机环境），海外/国内机器拿机后直接执行一条命令：

### 方式 A：克隆仓库 + Docker Compose（推荐，开箱即用）

```bash
git clone https://github.com/zhaozhang0924/yuanji-sla-benchmark.git && \
cd yuanji-sla-benchmark && \
docker compose run --rm bench setup
```

### 方式 B：免克隆仓库，直接用预构建镜像（GHCR）

```bash
docker run --rm --network host \
  -v "$PWD/datasets:/app/thvv/perf/datasets_clean" \
  -v "$PWD/results:/app/thvv/perf/results" \
  -v "$PWD/cache:/cache" \
  ghcr.io/zhaozhang0924/yuanji-sla-benchmark:latest setup
```

> 镜像内已预装 `Python 3.11`、`evalscope[perf]`、`transformers`、`modelscope`、`tiktoken`、`openpyxl`、`git-lfs`；容器采用 `--network host`，可直接压测宿主机 `127.0.0.1` 上刚部署好的 vLLM / SGLang / TRT-LLM 服务。

这条 `setup` 命令会自动完成：
1. **下载并校验数据集**：拉取 `1k ~ 512k` 共 8 档脱敏 + 前缀缓存命中压测数据集（约 382 MB），持久化保存在宿主机 `thvv/perf/datasets_clean/`（重建镜像不重复下载；海外机器直连公开 HTTPS，无需 SSH Key）。
2. **预下载 Tokenizer（海外/国内自适应）**：自动探测 `huggingface.co` 与 `modelscope.cn`，海外机器优先直连 HuggingFace，国内无代理机器自动回退 ModelScope，缓存持久化到宿主机。
3. **采集环境信息**：采集 OS、CPU、内存、磁盘、网络区域探测、依赖版本和数据集就绪状态，打印摘要并落盘到宿主机 `thvv/perf/results/env_info.json`。

常用可选参数：
```bash
# 全量初始化：同时装好 perf + 独立 eval 环境（evalscope==1.9.0）+ 性能 1k~1m 全 9 档 + 质量评测核心数据集
docker compose run --rm bench setup --all

# 仅补充安装独立 eval 环境与质量评测数据集（perf 仍保持默认 1k~512k）
docker compose run --rm bench setup --with-eval

# 只下载指定档位性能压测数据集（快速验证）
docker compose run --rm bench setup --buckets "1k 9k 32k"

# 单独采集/查看机器与环境信息（支持 --json）
docker compose run --rm bench env-info

# 国内机器构建镜像时可指定 PyPI 镜像加速
PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple docker compose build
```

---

## 二、一条 Docker 命令：全量性能压测

无需手动编辑 `.env`，直接通过命令行参数传入端点信息即可开跑（优先级：`CLI 参数 > 环境变量 > thvv/configs/.env`）。

### 1. 先跑 10 秒冒烟（推荐，确认连通与模型名无误）

```bash
docker compose run --rm bench perf bench 1k 20 1 \
  --url "https://你的服务地址/v1/chat/completions" \
  --api-key "你的API_KEY" \
  --model "你的模型名"
```

> 本机自建 vLLM / SGLang 无鉴权时，填 `--url "http://127.0.0.1:8000/v1/chat/completions" --api-key "EMPTY"` 即可。

### 2. 一条命令全量压测（`1k ~ 512k` × 并发梯度）

**前台执行（实时看日志）：**

```bash
docker compose run --rm bench perf bench-all \
  --url "https://你的服务地址/v1/chat/completions" \
  --api-key "你的API_KEY" \
  --model "你的模型名"
```

**后台执行（适合多小时全量压测，防 SSH 断线）：**

```bash
docker compose run -d --name yuanji-bench bench perf bench-all \
  --url "https://你的服务地址/v1/chat/completions" \
  --api-key "你的API_KEY" \
  --model "你的模型名"

# 查看实时进度
docker logs -f yuanji-bench
```

**Anthropic 协议（Claude 系列）：**

```bash
docker compose run --rm bench perf bench-all \
  --protocol anthropic \
  --url "https://api.anthropic.com/v1/messages" \
  --api-key "sk-ant-xxx" \
  --model "claude-3-5-sonnet-20241022"
```

**免克隆镜像直跑方式：**

```bash
docker run --rm --network host \
  -v "$PWD/datasets:/app/thvv/perf/datasets_clean" \
  -v "$PWD/results:/app/thvv/perf/results" \
  -v "$PWD/cache:/cache" \
  ghcr.io/zhaozhang0924/yuanji-sla-benchmark:latest perf bench-all \
    --url "https://你的服务地址/v1/chat/completions" \
    --api-key "你的API_KEY" \
    --model "你的模型名"
```

### 默认全量压测矩阵与常用参数

`bench-all` 默认跑 **8 个输入长度档位（`1k ~ 512k`）**，各档位按能力上限自动裁剪并发梯度，并在每组测量前自动执行仅 prefill 的短预热（`WARMUP_MAX_TOKENS=1`）：

| 档位 | 单条 Prompt 长度 | 目标前缀缓存命中率 | 默认并发梯度 | 默认请求数 |
|---|:---:|:---:|---|---|
| `1k` | ~1k tokens | 33.3% | `1 8 32 64 128` | 20 / 60 / 120 / 200 / 400 |
| `9k` / `16k` | ~9k / ~16k | 67.2% | `1 8 32 64 128` | 20 / 60 / 120 / 200 / 400 |
| `32k` | ~32k | 89.5% | `1 8 32 64 128` | 20 / 60 / 120 / 200 / 400 |
| `64k` | ~64k | 89.5% | `1 8 32 64` | 20 / 60 / 120 / 200 |
| `128k` | ~128k | 89.5% | `1 8 32` | 20 / 60 / 120 |
| `200k` | ~200k | 96.0% | `1 8 16` | 20 / 60 / 80 |
| `512k` | ~512k | 96.8% | `1 8` | 20 / 60 |
| `1m`（可选） | ~1M | 0%（冷启动） | `1 8` | 20 / 60（需 `--buckets "... 1m"` 显式启用） |

常用覆盖参数（直接追加在 `perf bench-all` 后面）：
- `--buckets "1k 9k 16k 32k 64k 128k 200k"`：按被测模型最大上下文裁剪档位（或加入 `1m`）
- `--concurrency "1 8 32"`：自定义并发梯度
- `--cooldown 30`：档间冷却秒数（默认 `120`）
- `--sr-min 99`：某档成功率低于 99% 时自动跳过剩余更高并发（默认 `0` 关闭）
- `--admission-model deepseek-v4.1-flash --admission-ratio 0.6`：指定 SLA 准入基线标准模型名与达标比例
- `--client "厂商或集群名"`：写入 Excel 报告文件名与署名
- `--tokenizer <repo>`：覆盖自动推断的 tokenizer（默认按 `--model` 自动匹配 GLM / DeepSeek / MiniMax / Kimi / Qwen / Llama / Claude / GPT）

---

## 三、让你的大模型 / AI Agent 在部署过程中自动调用本工具评测

当你使用 **Claude Code、Cursor、Codex、Antigravity、OpenClaw** 或自研运维 Agent 在机器上部署和调优模型服务（vLLM / SGLang / TensorRT-LLM / 推理网关）时，可以直接用下面两种方式接入：

### 方式 1：直接复制这段 Prompt 发给你的大模型（开箱即用）

> 将尖括号中的接口地址、密钥、模型名替换成实际值，发给正在部署服务的大模型即可：

```text
请使用 Docker 化性能压测工具 https://github.com/zhaozhang0924/yuanji-sla-benchmark 对当前部署的大模型服务进行标准 SLA 性能评测，并严格按以下步骤执行：

1. 使用 Docker 部署压测环境、下载数据集并采集环境信息（若当前目录尚无该仓库先 git clone）：
   git clone https://github.com/zhaozhang0924/yuanji-sla-benchmark.git && cd yuanji-sla-benchmark
   docker compose run --rm bench setup
   （注：容器使用 --network host 可直接访问宿主机 127.0.0.1 服务；海外机器会自动从公开 HTTPS 拉取数据集并优先走 HuggingFace 下载 tokenizer；环境信息会保存在宿主机 thvv/perf/results/env_info.json）

2. 先执行 1k 冒烟测试，验证接口连通性、鉴权与流式返回正常：
   docker compose run --rm bench perf bench 1k 20 1 \
     --url "<替换为完整接口地址，如 http://127.0.0.1:8000/v1/chat/completions>" \
     --api-key "<替换为 API_KEY，本地无鉴权填 EMPTY>" \
     --model "<替换为模型名>"
   读取生成的 thvv/perf/results/perf-1k-*/perf_summary.json，确认 overall.success_rate == 1.0 后再进入下一步；若失败请先根据错误信息修复服务配置。

3. 执行全量性能压测（可根据当前部署模型的 max_model_len 用 --buckets 调整档位）：
   docker compose run --rm bench perf bench-all \
     --url "<同上 API_URL>" \
     --api-key "<同上 API_KEY>" \
     --model "<同上 MODEL_NAME>"

4. 压测结束后，直接读取宿主机产物 thvv/perf/results/_group_*/perf_summary.json 和 thvv/perf/results/env_info.json，向我输出：
   - 总体 SLA 验收结论（overall.sla_pass）、总请求数、总成功率、不达标项明细；
   - 按「档位 × 并发」整理关键指标表（Success Rate / TTFT Avg & P90 / Output Rate(t/s) / Output TPS / Cache Hit Rate）；
   - 若存在高 TTFT、低前缀缓存命中率、429 限流或超时/OOM，结合当前部署参数（如 prefix caching、chunked prefill、max-num-seqs、TP/DP 并行度）给出具体调优建议；
   - 附上 HTML / Excel / JSON 报告的本地路径。
```

### 方式 2：作为标准 Agent Skill 接入

仓库根目录已提供标准格式的 [`SKILL.md`](./SKILL.md)（包含 Docker 优先执行流程、完整 CLI 参数约定及 `perf_summary.json` Schema）：
- 在 Claude Code / Cursor / Antigravity / Codex 中直接引用 `@SKILL.md`，或将 `SKILL.md` 放到 Agent 的 skills 目录；
- 每次压测结束会在宿主机自动生成结构化 **`perf_summary.json`**，大模型无需解析 HTML 或 Excel 即可一键读取全部 SLA 指标与失败分类，实现「部署 → 压测 → 读指标 → 调参 → 复测」自动闭环。

---

## 四、压测报告产物（自动落盘到宿主机）

所有产物通过 Docker 卷挂载直接输出到宿主机 `thvv/perf/results/_group_<时间戳>/`（全量）或 `thvv/perf/results/perf-<bucket>-<时间戳>/`（单档）：

| 产物 | 用途 | 内容说明 |
|---|---|---|
| `perf_summary.json` | **Agent / CI 程序读取** | 结构化 JSON：总体成功率、SLA 结论、各档位×并发的 TTFT/TTLT/Rate/ITL/TPS/TPM/缓存命中率、SLA 违规项与失败分类 |
| `性能测试报告.html` | **人类阅读版** | 单文件离线可开：总体结论 + SLA 标红 + 37 列并发梯度对比矩阵 + 失败分析 + 逐条失败请求 Body/响应明细 |
| `性能测试报告[-供应商].xlsx` | **交付归档版** | 指标交付表（与 HTML 同口径，SLA 不达标整行标红）+ SLA 判定标准 Sheet |
| `env_info.json` | **环境快照** | `thvv/perf/results/env_info.json`：OS / CPU / 内存 / 磁盘 / GPU / 网络区域 / 依赖与数据集校验状态 |

若压测中途中断，已落盘的 `benchmark_data.db` 不会丢失，可一键补生成全部报告：

```bash
docker compose run --rm bench perf report \
  --run-dir /app/thvv/perf/results/_group_<时间戳> \
  --model "你的模型名" \
  --summary-json /app/thvv/perf/results/_group_<时间戳>/perf_summary.json
```

---

## 五、效果评测（Eval，可选）

支持内置的 18 个精度/效果评测数据集（ArXiv-Math、GPQA-Diamond、HLE、MMLU-Pro、LiveCodeBench、SWE-Bench 及 6 个多模态数据集）。`eval` 使用独立的隔离虚拟环境（固定 `evalscope==1.9.0`），不会与性能压测的 `evalscope` 版本冲突：

```bash
# 方式 1：直接通过 setup --all（或在构建镜像时传 INSTALL_EVAL=1）一次性装好 perf + eval 全部环境与数据集
INSTALL_EVAL=1 docker compose build
docker compose run --rm bench setup --all

# 列出支持的 18 个数据集
docker compose run --rm bench eval list

# 一条命令启动质量评测（支持 --url/--api-key/--model 直传）
docker compose run --rm bench eval bench arxivmath \
  --url "https://你的服务地址/v1/chat/completions" \
  --api-key "你的密钥" \
  --model "你的模型名" \
  --limit 30 --repeats 1 --eval_batch_size 10
```

详见 [`thvv/eval/README.md`](./thvv/eval/README.md) 与效果验收基线 [`thvv/eval/效果验收标准.xlsx`](./thvv/eval/效果验收标准.xlsx)。

---

## 六、项目结构

```text
├── Dockerfile                         # Python 3.11 容器镜像（预装压测依赖与 git-lfs）
├── docker-compose.yml                 # 一键编排（--network host + 数据集/报告/缓存持久化挂载）
├── .github/workflows/docker-publish.yml  # 自动构建发布 GHCR 镜像
├── README.md / README_EN.md           # 中文 / 英文说明
├── SKILL.md                           # 标准 AI Agent Skill 规范
└── thvv/
    ├── cli.py                         # 统一 CLI（容器 ENTRYPOINT，支持 --url/--api-key/--model 直传）
    ├── quickstart.sh                  # 一键入口：setup / env-info / check / install / perf / eval
    ├── configs/                       # env.example 配置模板（可选持久化配置 configs/.env）
    ├── perf/                          # 性能压测模块
    │   ├── run.sh                     # check / bench / bench-all / report
    │   ├── datasets_clean/            # 9 档脱敏+前缀缓存压测数据集（1k~1m，Git LFS 托管）
    │   ├── scripts/
    │   │   ├── fetch_datasets.py      # 自动下载与 SHA256 校验数据集（支持空卷挂载与海外直连）
    │   │   ├── collect_env.py         # 机器/容器环境与网络区域采集器
    │   │   ├── setup_tokenizer.py     # 自动识别海外 HuggingFace / 国内 ModelScope 的分词器下载器
    │   │   ├── gen_perf_dashboard.py  # HTML + perf_summary.json 报告生成器
    │   │   ├── gen_report_from_db.py  # Excel 指标报告生成器
    │   │   ├── patch_cache_metrics.py # 流式 usage 缓存命中率重算
    │   │   ├── sla_eval.py            # 分桶 SLA 与准入判定
    │   │   └── warmup_short.py        # 预热阶段仅 prefill（max_tokens=1）补丁
    │   ├── 性能验收标准.xlsx
    │   └── results/                   # 压测产物（挂载至宿主机，已加入 .gitignore）
    └── eval/                          # 效果评测模块（18 个数据集）
```

---

## 七、常见问题与宿主机直跑兜底

- **海外机器网络与代理**：容器会自动继承宿主机的 `HTTP_PROXY` / `HTTPS_PROXY` / `HF_ENDPOINT` / `REGION` 环境变量；海外机器默认优先直连 HuggingFace 与 GitHub HTTPS，无需额外配置。
- **需要采集宿主机 GPU 型号时**：运行 `docker run --rm --gpus all ... env-info` 即可把宿主机 `nvidia-smi` 信息写入 `env_info.json`（注意：施压机本身不需要 GPU）。
- **无 Docker 环境（宿主机直接运行）**：同样兼容，直接执行 `bash thvv/quickstart.sh setup` 与 `python3 thvv/cli.py perf bench-all --url ... --api-key ... --model ...` 即可。
- **凭据安全**：不要把真实 `API_KEY` 提交到仓库；`configs/.env`、`results/` 均已加入 `.gitignore` 与 `.dockerignore`，报告生成时也会自动脱敏密钥字段。
