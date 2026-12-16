# Yuanji SLA Benchmark (THVV)

面向大模型推理服务（自建 vLLM / SGLang / TensorRT-LLM 或外部 API 供应商）的一体化 **SLA 性能压测**与**效果评测**工具集。支持 OpenAI / Anthropic 双协议，专为**海外 / 国内新机器开箱即用**和 **AI Agent 自动化调用**优化。

> **三步极速上手**：① 拿机一条命令装环境 + 下数据集 + 采环境信息 → ② 一条命令全量压测 → ③ 直接让你的大模型/AI Agent 在部署过程中自动调用评测。

[English README](./README_EN.md) ｜ [Agent Skill 规范 (`SKILL.md`)](./SKILL.md) ｜ [性能压测详细文档](./thvv/perf/README.md) ｜ [效果评测详细文档](./thvv/eval/README.md)

---

## 一、拿机一条命令：初始化环境 + 下载数据集 + 采集环境信息

无论机器在**海外**还是**国内**，也无需预先安装 `git-lfs`，拿到机器后直接执行一条命令：

```bash
git clone https://github.com/zhaozhang0924/yuanji-sla-benchmark.git && \
cd yuanji-sla-benchmark && \
bash thvv/quickstart.sh setup
```

> 如果仓库已经 clone 到本地，直接运行 `bash thvv/quickstart.sh setup`（或 `python3 thvv/cli.py setup`）即可。

这条命令会自动完成 4 件事：
1. **安装压测依赖**：自动检查并安装 `thvv/perf/requirements.txt`（`evalscope[perf]`、`transformers`、`modelscope`、`tiktoken`、`openpyxl`）。
2. **自动下载并校验数据集**：拉取 `1k ~ 512k` 共 8 个脱敏+前缀缓存命中压测数据集（`thvv/perf/datasets_clean/perf_zh_*.jsonl`，约 382 MB）。
   - 系统有 `git-lfs` 时优先走 `git lfs pull`；
   - **未安装 `git-lfs` 时自动启用内置纯 Python Git LFS 客户端**，直接走公开 HTTPS 拉取并逐文件校验 SHA256，海外机器零配置开箱即用。
3. **预下载 Tokenizer（自动适配海外/国内）**：自动探测 `huggingface.co` 与 `modelscope.cn` 连通性——海外机器优先直连 HuggingFace，国内无代理机器自动回退 ModelScope（可用 `REGION=overseas|cn` 或 `TOKENIZER_SOURCE=hf|modelscope` 显式指定）。
4. **采集并保存机器环境信息**：采集 OS、CPU、内存、磁盘、GPU（`nvidia-smi`）、Python/依赖版本、网络区域探测及数据集就绪状态，打印摘要并写入 `thvv/perf/results/env_info.json`。

常用可选参数：
```bash
bash thvv/quickstart.sh setup --all                  # 同时下载 1m 超长档（共 9 档，约 698 MB）
bash thvv/quickstart.sh setup --buckets "1k 9k 32k"  # 只下载指定档位数据集
bash thvv/quickstart.sh setup --with-eval            # 同时安装效果评测（eval）依赖
bash thvv/quickstart.sh env-info --json              # 单独查看/导出当前机器与环境 JSON 信息
```

---

## 二、一条命令全量压测（无需手动改 `.env`）

支持直接通过 **CLI 参数** 或 **环境变量** 传入端点信息（优先级：`CLI 参数 > 环境变量 > thvv/configs/.env`）。

### 1. 先跑 10 秒冒烟（推荐，确认连通与模型名无误）

```bash
python3 thvv/cli.py perf bench 1k 20 1 \
  --url "https://你的服务地址/v1/chat/completions" \
  --api-key "你的API_KEY" \
  --model "你的模型名"
```

> 本地部署（如 vLLM / SGLang）未开启鉴权时，填 `--api-key EMPTY` 即可。

### 2. 一条命令全量压测（`1k ~ 512k` × 并发梯度）

**方式 A：CLI 参数一行启动（推荐）**

```bash
python3 thvv/cli.py perf bench-all \
  --url "https://你的服务地址/v1/chat/completions" \
  --api-key "你的API_KEY" \
  --model "你的模型名"
```

**方式 B：环境变量一行启动**

```bash
API_URL="https://你的服务地址/v1/chat/completions" \
API_KEY="你的API_KEY" \
MODEL_NAME="你的模型名" \
bash thvv/quickstart.sh perf bench-all
```

**方式 C：Anthropic 协议（Claude 系列）**

```bash
python3 thvv/cli.py perf bench-all \
  --protocol anthropic \
  --url "https://api.anthropic.com/v1/messages" \
  --api-key "sk-ant-xxx" \
  --model "claude-3-5-sonnet-20241022"
```

**方式 D：持久化配置（适合长期固定测试同一端点）**

```bash
cp thvv/configs/env.example thvv/configs/.env   # 编辑填写 API_URL / API_KEY / MODEL_NAME
bash thvv/quickstart.sh perf bench-all
```

### 默认全量压测矩阵与常用调参

`bench-all` 默认跑 **8 个长度档位（`1k 9k 16k 32k 64k 128k 200k 512k`）**，各档位按能力上限自动裁剪并发梯度，并在每组测量前自动做仅 prefill 的短预热（`WARMUP_MAX_TOKENS=1`）消除前缀缓存冷启动偏差：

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

常用覆盖参数：
- `--buckets "1k 9k 16k 32k 64k 128k 200k"`：按被测模型最大上下文裁剪档位（或加入 `1m`）
- `--concurrency "1 8 32"`：自定义并发梯度
- `--cooldown 30`：档间冷却秒数（默认 `120`）
- `--sr-min 99`：成功率低于 99% 时跳过该档剩余更高并发（默认 `0` 关闭）
- `--admission-model deepseek-v4.1-flash --admission-ratio 0.6`：指定准入基线标准模型名与达标比例
- `--client "厂商或集群名"`：写入 Excel 报告文件名与署名
- `--tokenizer <repo>`：覆盖自动推断的 tokenizer（缺省按模型名自动识别 GLM / DeepSeek / MiniMax / Kimi / Qwen / Llama / Claude / GPT 等）

---

## 三、让你的大模型 / AI Agent 自动调用本工具评测

如果你正在使用 **Claude Code、Cursor、Codex、Antigravity、OpenClaw** 或自研运维/部署 Agent 来部署和调优推理引擎（vLLM / SGLang / TRT-LLM / 推理网关），可以直接采用以下两种方式让大模型自动完成「初始化 → 冒烟 → 全量压测 → 读取结果 → 给出 SLA 结论与调优建议」闭环。

### 方式 1：直接复制下面这段 Prompt 发给你的大模型（开箱即用）

> 把尖括号里的地址、密钥、模型名替换成你的实际服务即可：

```text
请使用性能压测工具 https://github.com/zhaozhang0924/yuanji-sla-benchmark 对当前部署的大模型服务进行标准 SLA 性能评测，并严格按以下步骤执行：

1. 准备环境与数据集（若当前目录还没有该仓库则先 git clone）：
   git clone https://github.com/zhaozhang0924/yuanji-sla-benchmark.git && cd yuanji-sla-benchmark
   bash thvv/quickstart.sh setup
   （注：无需安装 git-lfs，海外机器会自动通过 HTTPS 拉取数据集并优先从 HuggingFace 下载 tokenizer，环境信息保存在 thvv/perf/results/env_info.json）

2. 先执行 1k 冒烟验证连通性与接口协议：
   python3 thvv/cli.py perf bench 1k 20 1 \
     --url "<替换为完整接口地址，如 http://127.0.0.1:8000/v1/chat/completions>" \
     --api-key "<替换为 API_KEY，本地无鉴权填 EMPTY>" \
     --model "<替换为模型名>"
   确认生成的 thvv/perf/results/perf-1k-*/perf_summary.json 中 success_rate 为 1.0 后再进入下一步；若失败请先根据错误信息排查服务配置。

3. 执行全量性能压测（如需按模型最大上下文调整档位，可通过 --buckets 指定）：
   python3 thvv/cli.py perf bench-all \
     --url "<同上 API_URL>" \
     --api-key "<同上 API_KEY>" \
     --model "<同上 MODEL_NAME>"

4. 读取本次全量压测生成的结构化摘要文件 thvv/perf/results/_group_*/perf_summary.json（以及 env_info.json），向我输出：
   - 总体 SLA 是否达标（overall.sla_pass）、总请求数、总成功率、不达标项明细；
   - 按档位 × 并发汇总关键指标表（Success Rate / TTFT Avg & P90 / Output Rate(t/s) / Output TPS / Cache Hit Rate）；
   - 若存在高延迟、低缓存命中率或失败（429/超时/5xx），结合当前部署参数给出可执行的调优建议；
   - 附上 HTML / Excel / JSON 报告的本地绝对路径。
```

### 方式 2：作为标准 Agent Skill 接入

仓库根目录已提供标准格式的 [`SKILL.md`](./SKILL.md)（含 YAML Frontmatter、完整 CLI 参数约定与 `perf_summary.json` Schema），支持以下接入方式：
- 在 Claude Code / Cursor / Antigravity / Codex 中直接引用 `@SKILL.md`，或将本仓库的 `SKILL.md` 复制到你的 skills 目录（如 `.claude/skills/yuanji-sla-benchmark/SKILL.md`）；
- 每次压测结束自动产出的 **`perf_summary.json`** 专为程序与大模型读取设计，无需解析 HTML 或二进制 Excel 即可直接获取全部聚合指标、SLA 判定结论与失败原因分布。

---

## 四、压测产物与报告说明

每次压测完成后，产物自动生成在 `thvv/perf/results/_group_<时间戳>/`（全量）或 `thvv/perf/results/perf-<bucket>-<时间戳>/`（单档），共包含 **3 份核心报告** + 环境快照：

| 产物 | 用途 | 内容说明 |
|---|---|---|
| `perf_summary.json` | **Agent / CI 程序读取** | 结构化 JSON：总体成功率、SLA 是否通过、各档位×并发的 TTFT/TTLT/Rate/ITL/TPS/TPM/缓存命中率、SLA 违规项与失败分类 |
| `性能测试报告.html` | **人类阅读版** | 单文件离线可开：总体结论 + SLA 标红 + 37 列全指标并发梯度表 + 失败原因聚合 + 逐条失败请求 Body/响应明细 |
| `性能测试报告[-供应商].xlsx` | **交付归档版** | 指标 Sheet（与 HTML 完全同口径，SLA 不达标整行标红）+ SLA 判定标准 Sheet |
| `env_info.json` | **环境归档** | `thvv/perf/results/env_info.json`：记录施压机 OS / CPU / 内存 / GPU / 网络区域 / 依赖与数据集校验状态 |

中途中断（Ctrl+C 或异常退出）后，已落盘的 `benchmark_data.db` 不会丢失，可用以下命令补出全部报告（含 `perf_summary.json`）：

```bash
python3 thvv/cli.py perf report \
  --run-dir thvv/perf/results/_group_<时间戳> \
  --model "你的模型名" \
  --summary-json thvv/perf/results/_group_<时间戳>/perf_summary.json
```

---

## 五、效果评测（Eval，可选）

本仓库同时内置 **18 个主流精度/效果评测数据集**（ArXiv-Math、AIME25、GPQA-Diamond、HLE、tau2-bench、MMLU-Pro、SimpleQA、LongBench v2、LiveCodeBench、SWE-Bench 及 6 个多模态数据集）。详见 [`thvv/eval/README.md`](./thvv/eval/README.md)。

```bash
# 安装效果评测依赖（evalscope 固定 1.9.0）
bash thvv/quickstart.sh setup --with-eval --skip-datasets --skip-tokenizer

# 列出支持的 18 个数据集
python3 thvv/cli.py eval list

# 运行单数据集或全量评测
API_URL="https://你的服务地址/v1/chat/completions" API_KEY="你的密钥" MODEL_NAME="你的模型名" \
  python3 thvv/cli.py eval bench arxivmath --limit 30 --repeats 1 --eval_batch_size 10
```

> 效果验收基线见 [`thvv/eval/效果验收标准.xlsx`](./thvv/eval/效果验收标准.xlsx)；需要 LLM Judge 的数据集（`hle` / `simple_qa`）需传入 `--judge_api_key`。

---

## 六、目录结构

```text
├── README.md / README_EN.md           # 中文 / 英文使用说明
├── SKILL.md                           # 标准 AI Agent Skill 规范（供大模型直接调用）
└── thvv/
    ├── quickstart.sh                  # 一键入口：setup / env-info / check / install / perf / eval
    ├── cli.py                         # 统一 Python CLI（支持 --url/--api-key/--model 等 CLI 参数直传）
    ├── configs/
    │   ├── env.example                # 配置模板（复制为 configs/.env 持久化使用）
    │   └── README.md                  # 配置项说明
    ├── perf/                          # 性能压测模块
    │   ├── run.sh                     # check / bench / bench-all / report
    │   ├── requirements.txt           # 压测依赖（evalscope[perf]>=0.13.0）
    │   ├── datasets_clean/            # 9 档脱敏+前缀缓存命中压测数据集（1k~1m，Git LFS 托管）
    │   ├── scripts/
    │   │   ├── fetch_datasets.py      # 免 git-lfs 数据集下载与 SHA256 校验器（海外/国内通用）
    │   │   ├── collect_env.py         # 机器硬件/网络区域/依赖/数据集环境采集器
    │   │   ├── setup_tokenizer.py     # 自动识别海外 HuggingFace / 国内 ModelScope 的分词器下载器
    │   │   ├── gen_perf_dashboard.py  # HTML + perf_summary.json 报告生成器
    │   │   ├── gen_report_from_db.py  # Excel 指标报告生成器
    │   │   ├── patch_cache_metrics.py # 流式 usage 缓存命中率重算
    │   │   ├── sla_eval.py            # 分桶 SLA 与准入判定单一事实源
    │   │   └── warmup_short.py        # 预热阶段仅 prefill（max_tokens=1）补丁
    │   ├── 性能验收标准.xlsx          # SLA 性能验收标准
    │   └── results/                   # 压测产物（已加入 .gitignore，不入库）
    └── eval/                          # 效果评测模块（18 个数据集）
        ├── run.sh
        ├── requirements.txt           # 固定 evalscope==1.9.0
        ├── 效果验收标准.xlsx
        └── scripts/
```

---

## 七、常见问题与凭据安全

- **海外机器连 ModelScope 慢/失败怎么办？**
  `setup_tokenizer.py` 默认自动探测 `huggingface.co` 连通性，海外机器优先使用 HuggingFace；也可显式指定 `REGION=overseas` 或 `TOKENIZER_SOURCE=hf`。国内无代理机器可设 `REGION=cn` 或 `HF_ENDPOINT=https://hf-mirror.com`。
- **机器没有安装 `git-lfs` 怎么办？**
  直接运行 `bash thvv/quickstart.sh setup` 即可。内置的 `fetch_datasets.py` 通过标准 HTTPS Git LFS Batch API 下载并校验 SHA256，不依赖系统 `git-lfs` 二进制，也不需要 GitHub SSH Key；企业内网还可通过 `--base-url <镜像地址>` 指定内网文件源。
- **凭据安全**：不要把真实 `API_KEY` 写入代码或提交到仓库；`configs/.env`、`results/` 均已被 `.gitignore` 排除，报告生成时也会自动脱敏配置中的密钥字段。
