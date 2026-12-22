# Yuanji SLA Benchmark (THVV)

面向大模型推理服务（自建 SGLang / vLLM / TensorRT-LLM 或外部 API 供应商）的一体化 **SLA 性能压测**与**质量评测**工具集，支持 OpenAI / Anthropic 双协议。

采用**纯命令行 + 独立隔离虚拟环境**方案（**无需 Docker**，完美适配 Vast.ai / RunPod / K8s GPU 容器及海外/国内裸机与虚拟机），自动隔离宿主机和推理框架 Python 环境，绝不污染 SGLang / vLLM 依赖。

> **四步全流程**：
> 1. **拿机一条命令全量安装**：`setup --all`（独立 `perf` + `eval` 隔离环境、全局命令、全部性能与质量数据集、分词器、机器环境采集）
> 2. **一条命令全量压测 / 评测**：支持前台直跑或 `yuanji-bench-bg` 后台持久化运行（断 SSH 不中断）
> 3. **让大模型自动调用评测**：直接复制内置 Prompt 或接入 [`SKILL.md`](./SKILL.md)
> 4. **一条命令彻底卸载**：`yuanji-bench uninstall` 一键停止所有后台任务并卸载全部服务与虚拟环境

[English README](./README_EN.md) ｜ [Agent Skill (`SKILL.md`)](./SKILL.md) ｜ [性能压测详细文档](./thvv/perf/README.md) ｜ [效果评测详细文档](./thvv/eval/README.md)

---

## ⚡ 极速上手：一键复制发给大模型 / AI Agent

> 打开仓库直接复制下方任一段发给 **Claude Code / Cursor / Codex / Antigravity / OpenClaw**，把尖括号里的地址、密钥、模型名替换后即可自动安装、准备数据集并完成压测（**国内/国产机器自动识别并走 ModelScope + 国内 PyPI 镜像**）：

### A. 一键复制：多轮高缓存场景快速压测（`chat` / `code` / `agent`，KV > 90%）

```text
请使用 https://github.com/zhaozhang0924/yuanji-sla-benchmark 的标准 Skill，快速对我当前的大模型服务执行多轮高缓存（KV > 90%）场景压测（chat / code / agent 任选其一或全跑，底层参数已默认配好）：

1. 拉取仓库并初始化 perf 隔离环境（不污染宿主机 SGLang/vLLM；国内机器自动走 PyPI 国内源 + ModelScope，避免 Git LFS 卡住）：
   GIT_LFS_SKIP_SMUDGE=1 git clone https://github.com/zhaozhang0924/yuanji-sla-benchmark.git && cd yuanji-sla-benchmark
   bash thvv/quickstart.sh setup

2. （可选）将该仓库 SKILL.md 安装到当前 Agent 的 skills 目录，后续可直接调用：
   mkdir -p ~/.claude/skills/yuanji-sla-benchmark && cp SKILL.md ~/.claude/skills/yuanji-sla-benchmark/SKILL.md

3. 一键自动生成对应场景多轮数据集并执行快速压测（默认 4 组 128-token 共享底盘 + warmup_num=8，确保 KV > 90%；若需后台运行请改用 yuanji-bench-bg start）：
   yuanji-bench perf chat  --url "<替换为完整接口地址，如 http://127.0.0.1:18000/v1/chat/completions>" --api-key "<替换为 API_KEY，本地无鉴权填 EMPTY>" --model "<替换为模型名>"
   yuanji-bench perf code  --url "<同上 API_URL>" --api-key "<同上 API_KEY>" --model "<同上 MODEL_NAME>"
   yuanji-bench perf agent --url "<同上 API_URL>" --api-key "<同上 API_KEY>" --model "<同上 MODEL_NAME>"

4. 压测结束后，直接读取每个场景目录 thvv/perf/results/perf-scenario-<scene>-*/ 下的 perf_summary.json 与 scenario_check.json，输出：
   - 每个场景（chat / code / agent）的成功率、TTFT Avg/P90、Output Rate(t/s)、Output TPS；
   - 实际 KV 缓存命中率（actual_kv_hit）及是否达标 >= 90%（kv_hit_pass）；若未达标，排查 prefix caching、多实例路由打散与 warmup_num；
   - 附上 HTML / Excel / JSON 报告本地绝对路径。
```

### B. 一键复制：全量 SLA 矩阵压测（`1k ~ 512k`）

```text
请使用性能与质量评测工具 https://github.com/zhaozhang0924/yuanji-sla-benchmark 对当前部署的大模型服务进行标准 SLA 性能评测，并严格按以下步骤执行：

1. 全量初始化独立环境、数据集与环境信息（自动识别国内/海外网络，国内自动走国内 PyPI 源 + ModelScope）：
   GIT_LFS_SKIP_SMUDGE=1 git clone https://github.com/zhaozhang0924/yuanji-sla-benchmark.git && cd yuanji-sla-benchmark
   bash thvv/quickstart.sh setup --all

2. 先执行 1k 冒烟测试，验证接口连通性、鉴权与流式返回正常：
   yuanji-bench perf bench 1k 20 1 \
     --url "<替换为完整接口地址，如 http://127.0.0.1:18000/v1/chat/completions>" \
     --api-key "<替换为 API_KEY，本地无鉴权填 EMPTY>" \
     --model "<替换为模型名>"
   读取生成的 thvv/perf/results/perf-1k-*/perf_summary.json，确认 overall.success_rate == 1.0 后再进入下一步；若失败请先根据错误信息排查服务配置。

3. 执行全量性能压测（后台运行用 yuanji-bench-bg start；如需按 max_model_len 裁剪档位可传 --buckets；如同时测算单机收益与保本折数可附加 --monthly-cost / --input-price / --cache-hit-price / --output-price）：
   yuanji-bench perf bench-all \
     --url "<同上 API_URL>" \
     --api-key "<同上 API_KEY>" \
     --model "<同上 MODEL_NAME>"

4. 压测结束后，直接读取结构化摘要文件 thvv/perf/results/_group_*/perf_summary.json 和 thvv/perf/results/env_info.json，向我输出：
   - 总体 SLA 验收结论（overall.sla_pass）、总请求数、总成功率、不达标项明细；
   - 按「档位 × 并发」整理关键指标表（Success Rate / TTFT Avg & P90 / Output Rate(t/s) / Output TPS / Cache Hit Rate）；
   - 若配置了成本参数（perf_summary.json 含 revenue 字段），同步汇总单台月租金、满载月收入、30%/50% 负载保本折数与核心利润点；
   - 若存在高 TTFT、低前缀缓存命中率、429 限流或超时/OOM，结合当前部署参数给出具体调优建议；
   - 附上 HTML / Excel / JSON 报告的本地绝对路径。
```

---

## 一、拿机一条命令：部署环境 + 下载全部数据集 + 采集环境信息

拿到任何**国内/国产**或**海外**机器（无论是否安装 `git-lfs`、无论宿主机是否有 SGLang/vLLM 环境），直接执行一条命令（加上 `GIT_LFS_SKIP_SMUDGE=1` 避免 `git clone` 阶段被 GitHub LFS 阻塞）：

```bash
GIT_LFS_SKIP_SMUDGE=1 git clone https://github.com/zhaozhang0924/yuanji-sla-benchmark.git && \
cd yuanji-sla-benchmark && \
bash thvv/quickstart.sh setup --all
```

> - 若只需要性能压测（不含质量评测及 `1m` 超长档），去掉 `--all` 运行 `bash thvv/quickstart.sh setup` 即可。
> - **国内 / 国产机器自动加速**：`setup` 会自动对比 `modelscope.cn` 与 `huggingface.co` 延迟，国内机器自动切换：
>   - **PyPI 镜像**：自动探测阿里云 / 清华 / 腾讯云最快镜像（可用 `--pypi-index` 覆盖）；
>   - **Tokenizer、Eval 数据集、SWE-smith 语料**：默认直走 **ModelScope**，并将本地缓存绝对路径直接传给 `evalscope`，运行期零访问 HuggingFace；
>   - **性能数据集（`1k~1m`）**：默认 4 线程并发 + 失败重试 + 国内代理回退；如已有内网对象存储或 ModelScope 数据集镜像，直接传 `--ms-dataset-repo <owner/repo>` 或 `--base-url <URL>` 即可全速直下。
> - 也可显式强制国内模式：`REGION=cn bash thvv/quickstart.sh setup --all`（或 `--region cn`）。

`setup --all` 会自动完成以下 5 件事（优先使用 `uv` 极速安装，海外机器全程约 1 分钟）：
1. **建立独立性能压测环境（`.venv`）**：自动创建独立 Python 虚拟环境安装 `thvv/perf/requirements.txt`（`evalscope[perf]`、`transformers`、`modelscope`、`tiktoken`、`openpyxl`），**不碰宿主机或 `/opt/sglang` 环境**；同时注册全局命令 `yuanji-bench` 与 `yuanji-bench-bg`。
2. **建立独立质量评测环境（`.venv-eval`）**：自动创建独立虚拟环境安装 `thvv/eval/requirements.txt`（固定 `evalscope==1.9.0`），与性能压测版本完全隔离、零冲突。
3. **下载并校验全部数据集**：
   - **性能压测全 9 档（`1k ~ 1m`，共 698 MB）**：有 `git-lfs` 优先走 `git lfs pull`，无 `git-lfs` 时内置纯 Python HTTPS Git LFS 客户端自动拉取并校验 SHA256（海外机器免 SSH Key 直连）。
   - **质量评测默认 6 个核心数据集（共 ~712 MB）**：自动预缓存 **ArXiv-Math** (`arxivmath`)、**AIME-2025** (`aime25`)、**MMLU-Pro** (`mmlu_pro`)、**GPQA-Diamond** (`gpqa_diamond`)、**Humanity's-Last-Exam** (`hle`)、**LongBench-v2** (`longbench_v2`) 到 `thvv/eval/datasets/repos/`（海外优先 HuggingFace，受限/404 自动回退 ModelScope；评测时自动走本地缓存；其余数据集可通过 `--eval-datasets <name>` 按需预下载）。
4. **预下载 Tokenizer**：自动探测海外 HuggingFace / 国内 ModelScope，预缓存默认分词器 `zai-org/GLM-4.6`（可用 `REGION=overseas|cn` 或 `TOKENIZER_SOURCE=hf|modelscope` 指定）。
5. **采集并保存环境快照**：采集 OS、CPU、内存、磁盘、GPU（`nvidia-smi`）、网络区域延迟、perf/eval 版本及数据集就绪状态，落盘到 `thvv/perf/results/env_info.json`。

常用安装/检查命令：
```bash
yuanji-bench check                         # 检查 perf/eval 双环境、全局命令、性能 9 档与默认质量 6 集缓存状态
yuanji-bench env-info                      # 打印机器硬件/GPU/网络区域/数据集信息（加 --json 导出 JSON）
yuanji-bench setup --buckets "1k 9k 32k"   # 仅补拉指定档位性能数据集
yuanji-bench setup --with-eval             # 在已有 perf 基础上补充安装 eval 环境与质量数据集
```

---

## 二、一条命令全量压测与质量评测（支持后台持久化运行）

完成 `setup` 后，在机器**任意目录**均可直接使用 `yuanji-bench`（前台）或 `yuanji-bench-bg`（后台守护，断开 SSH 不中断）。无需手动改 `.env`（优先级：`CLI 参数 > 环境变量 > thvv/configs/.env`）。

### 1. 先跑 10 秒冒烟（推荐，确认连通与模型名无误）

```bash
yuanji-bench perf bench 1k 20 1 \
  --url "http://127.0.0.1:18000/v1/chat/completions" \
  --api-key "EMPTY" \
  --model "你的模型名"
```

> 本地部署（如 SGLang / vLLM）无鉴权填 `--api-key EMPTY`；云端 API 替换为完整 `/v1/chat/completions` 地址与真实密钥即可。

### 2. 一条命令全量性能压测（`1k ~ 512k` × 并发梯度）

**后台运行（推荐，适合多小时全量压测，断 SSH 不中断）：**

```bash
yuanji-bench-bg start perf bench-all \
  --url "http://127.0.0.1:18000/v1/chat/completions" \
  --api-key "EMPTY" \
  --model "你的模型名"

# 后台任务管理
yuanji-bench-bg status          # 查看所有任务 PID / 状态 / 日志路径
yuanji-bench-bg logs            # 实时跟踪最新任务日志
yuanji-bench-bg stop            # 停止最新任务（stop-all 停止全部）
```

**前台运行：**

```bash
yuanji-bench perf bench-all \
  --url "https://你的服务地址/v1/chat/completions" \
  --api-key "你的API_KEY" \
  --model "你的模型名"
```

**Anthropic 协议（Claude 系列）：**

```bash
yuanji-bench perf bench-all \
  --protocol anthropic \
  --url "https://api.anthropic.com/v1/messages" \
  --api-key "sk-ant-xxx" \
  --model "claude-3-5-sonnet-20241022"
```

### 3. 场景化多轮高缓存压测（`chat` / `code` / `agent`，KV > 90%）

针对真实多人并发多轮场景，内置三套预设 Profile（定义在 [`thvv/perf/scenarios.json`](./thvv/perf/scenarios.json)），底层参数（共享底盘 `C0`、单轮增量 `Δ`、`max_tokens`、轮数、`warmup_num=8`）默认配好，采用 **4 组 128-token 对齐共享底盘 + 全局唯一增量**，预热后 KV 缓存命中率稳定超过 **90%**（跑完自动输出 `scenario_check.json` 核验结果）：

| 场景 | 语料来源 | 共享底盘 `C0` | 单轮增量 `Δ` | `max_tokens` | 轮数 | 默认 `N/P` | 预热预计 KV% | 冷启预计 KV% |
|---|---|---:|---:|---:|---:|:---:|---:|---:|
| **`chat`** | `datasets_clean` 中文语料 | `10,240` | `256` | `384` | `12` | `20 / 8` | **`95.66%`** | `89.57%` |
| **`code`** | `SWE-smith-trajectories` | `131,072` | `1,600` | `512` | `12` | `16 / 4` | **`98.57%`** | **`91.00%`** |
| **`agent`** | `SWE-smith-trajectories` | `61,440` | `1,024` | `1,280` | `12` | `16 / 4` | **`97.08%`** | **`90.26%`** |

```bash
# 查看三套场景默认参数与预计 KV 命中率
yuanji-bench perf scenarios

# 一条命令开跑（数据集缺失时自动拉取/构建，支持 yuanji-bench-bg start 后台运行）
yuanji-bench perf chat  --url "http://127.0.0.1:18000/v1/chat/completions" --api-key "EMPTY" --model "你的模型名"
yuanji-bench perf code  --url "http://127.0.0.1:18000/v1/chat/completions" --api-key "EMPTY" --model "你的模型名"
yuanji-bench perf agent --url "http://127.0.0.1:18000/v1/chat/completions" --api-key "EMPTY" --model "你的模型名"

# 按需覆盖会话数/并发或目标阈值
yuanji-bench-bg start perf code 16 4 --url ... --api-key ... --model ... --target-kv 0.95

# 如需直接回放原始 SWE-smith-trajectories（无 Docker，xml/ticks/tool 分片）
yuanji-bench perf bench-swe 20 4 --url ... --api-key ... --model ... --swe-split xml --max-turns 10 --max-tokens 1024
```

常用覆盖参数：`--init-ctx`、`--delta-tokens`、`--max-turns`、`--max-tokens`、`--target-kv`、`--warmup-num`、`--swe-split`、`--dataset-path`。

### 4. 一条命令质量评测（自动切入独立 `evalscope==1.9.0` 环境）

```bash
# 查看支持的 18 个数据集
yuanji-bench eval list

# 后台跑单/多数据集质量评测（已预缓存的数据集直接离线读取，无需重新下载）
yuanji-bench-bg start eval bench arxivmath,gpqa_diamond \
  --url "http://127.0.0.1:18000/v1/chat/completions" \
  --api-key "EMPTY" \
  --model "你的模型名" \
  --limit 30 --repeats 1 --eval_batch_size 10
```

> 需要 LLM Judge 的数据集（`hle` / `simple_qa`）需额外传 `--judge_api_key <KEY>`；详见 [`thvv/eval/README.md`](./thvv/eval/README.md) 与效果验收标准 [`thvv/eval/效果验收标准.xlsx`](./thvv/eval/效果验收标准.xlsx)。

### 5. 自动算保本折数 & 生成单机收益矩阵报告（可选）

支持按**单台月租金**（如 `50000` 元/台·月）或**卡时价 × 汇率**（如 `6 USD/卡·时 × 6.69`）结合模型官方输入/缓存命中/输出单价，自动算出各负载率（20%–60%）下的**保本折数**、各折扣（1–10 折）下的**保本负载率**与**月利润矩阵（万元/台·月）**：

- **压测时自动出收益矩阵**：只需在 `perf bench` / `perf bench-all` 中附加 `--monthly-cost`（或 `--gpu-hourly-usd`）及价格参数，生成的 **`性能测试报告.xlsx`** 会自动追加三张带动态联动公式的工作表（`收益参数`、`收益矩阵`、`收益明细`），**`性能测试报告.html`** 会自动新增「单机收益成本与保本折数矩阵」章节，**`perf_summary.json`** 也会附带完整 `revenue` 结构化字段：
  ```bash
  yuanji-bench-bg start perf bench-all \
    --url "http://127.0.0.1:18000/v1/chat/completions" \
    --api-key "EMPTY" \
    --model "glm-5.3" \
    --machine-name "RTX-PRO-6000" \
    --monthly-cost 50000 --gpu-count 8 \
    --input-price 8 --cache-hit-price 2 --output-price 28
  ```
- **对已有压测结果单独算折数 & 出表**（或手工输入 QPS/Token 快速测算）：
  ```bash
  # 基于已有压测目录直接算折数并导出《单机收益矩阵报告.xlsx》
  yuanji-bench revenue \
    --run-dir thvv/perf/results/_group_<时间戳> \
    --model glm-5.3 \
    --monthly-cost 50000 --gpu-count 8 \
    --input-price 8 --cache-hit-price 2 --output-price 28

  # 按卡时价 + 汇率测算（如 B300 8 卡 @ $6/卡·时）
  yuanji-bench revenue \
    --model GLM-5.3 --machine-name B300 \
    --qps 9.5612 --avg-input 33374 --avg-output 516 --cache-hit-rate 0.859 \
    --gpu-hourly-usd 6 --usd-cny-rate 6.69 --gpu-count 8 \
    --input-price 8 --cache-hit-price 2 --output-price 28
  ```

收益测算常用参数（同时支持 CLI 参数、环境变量及 `configs/.env`，优先级 `CLI > 环境变量 > .env`）：

| CLI 参数 | 环境变量 | 说明 | 默认值 |
|---|---|---|---|
| `--monthly-cost` | `MONTHLY_COST` | 单台月租金（元/台·月，如 `50000` = 5 万元/月，>0 时优先于卡时价） | `0` |
| `--gpu-hourly-usd` | `GPU_HOURLY_USD` | 单卡小时价（美元/卡·小时，未设 `MONTHLY_COST` 时生效） | `0` |
| `--usd-cny-rate` | `USD_CNY_RATE` | 人民币/美元汇率 | `6.69` |
| `--gpu-count` | `GPU_COUNT` | 每台卡数（用于计算单卡月租金与单卡月利润） | `8` |
| `--machine-name` | `MACHINE_NAME` | 机型名称（展示在报告标题，如 `B300` / `RTX-PRO-6000`） | `<N>卡单机` |
| `--input-price` | `INPUT_PRICE` | 输入（未命中）官方单价（元/百万 token；不填则按模型名查内置价目表） | 按模型预设 |
| `--cache-hit-price` | `CACHE_HIT_PRICE` | 缓存命中官方单价（元/百万 token） | 按模型预设 |
| `--output-price` | `OUTPUT_PRICE` | 输出官方单价（元/百万 token） | 按模型预设 |
| `--cache-hit-rate-override` | `CACHE_HIT_RATE_OVERRIDE` | 网关不返回 `cached_tokens` 时手动指定命中率口径（如 `0.859` 或 `85.9%`） | 取实测值 |
| `--rev-bucket` / `--rev-parallel` | `REV_BUCKET` / `REV_PARALLEL` | 指定取哪一档位×并发作为收益基点 | 自动选成功率≥99%最高 QPS 点 |
| `--load-rates` / `--discounts` | `REVENUE_LOAD_RATES` / `REVENUE_DISCOUNTS` | 自定义负载率列与折扣行 | `20%~60%` / `1~10 折` |

> 完整计算公式（会话轮次反推、5m/1h 缓存写入价、保本折数、保本负载率）与内置模型价格预设表详见 [`thvv/perf/README.md`](./thvv/perf/README.md#单机收益成本与保本折数测算calc_revenuepy)。

### 默认全量性能压测矩阵与常用参数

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

常用覆盖参数（追加在 `perf bench-all` 后）：
- `--buckets "1k 9k 16k 32k 64k 128k 200k"`：按模型最大上下文裁剪档位（或加入 `1m`）
- `--concurrency "1 8 32"`：自定义并发梯度
- `--cooldown 30`：档间冷却秒数（默认 `120`）
- `--sr-min 99`：某档成功率低于 99% 时自动跳过该档剩余更高并发（默认 `0` 关闭）
- `--admission-model deepseek-v4.1-flash --admission-ratio 0.6`：指定 SLA 准入基线标准模型名与达标比例
- `--client "厂商或集群名"`：写入 Excel 报告文件名与署名
- `--tokenizer <repo>`：覆盖自动推断的 tokenizer（缺省按 `--model` 自动识别 GLM / DeepSeek / MiniMax / Kimi / Qwen / Llama / Claude / GPT）

---

## 三、让你的大模型 / AI Agent 在部署过程中自动调用本工具评测

支持 **Claude Code、Cursor、Codex、Antigravity、OpenClaw** 或自研运维/部署 Agent：
- **直接复制开箱即用 Prompt**：已置顶到文首 [⚡ 极速上手：一键复制发给大模型 / AI Agent](#-极速上手一键复制发给大模型--ai-agent)（含「快速场景压测」与「全量 SLA 矩阵」两套 Prompt）。
- **作为标准 Agent Skill 接入**：仓库根目录已提供标准格式的 [`SKILL.md`](./SKILL.md)（包含完整 CLI 流程、`yuanji-bench-bg` 后台管理、`uninstall` 清理及 `perf_summary.json` Schema）：
  - 在 Claude Code / Cursor / Antigravity / Codex 中直接引用 `@SKILL.md`，或复制到 Agent 的 skills 目录；
  - 每次压测结束自动产出 **`perf_summary.json`**，大模型无需解析 HTML/Excel 即可直接读取全部 SLA 指标与失败原因分布，完成「部署 → 压测 → 读指标 → 调参 → 复测」闭环。

---

## 四、一条命令卸载所有服务与环境（`uninstall`）

评测完成后，如需清理这台机器上的所有后台压测/评测任务与安装环境，直接执行：

```bash
# 标准卸载：停止所有后台任务与残留进程 + 移除全局命令(yuanji-bench / yuanji-bench-bg) + 删除隔离虚拟环境(.venv / .venv-eval)
# （默认保留已生成的测试报告，方便后续下载归档）
yuanji-bench uninstall

# 彻底卸载：停止所有服务 + 卸载环境与命令 + 清除已下载的性能/质量数据集缓存 + 删除全部报告、日志与 configs/.env
yuanji-bench uninstall --purge

# 彻底卸载并同时删除整个仓库目录
yuanji-bench uninstall --remove-repo
```

> 若全局命令已被移除，也可直接在仓库目录运行 `bash thvv/quickstart.sh uninstall [--purge|--remove-repo]`。

---

## 五、压测与评测产物说明

每次性能压测产物输出在 `thvv/perf/results/_group_<时间戳>/`（全量）或 `thvv/perf/results/perf-<bucket>-<时间戳>/`（单档）：

| 产物 | 用途 | 内容说明 |
|---|---|---|
| `perf_summary.json` | **Agent / CI 程序读取** | 结构化 JSON：总体成功率、SLA 结论、各档位×并发 TTFT/TTLT/Rate/ITL/TPS/TPM/缓存命中率、SLA 违规项与失败分类 |
| `性能测试报告.html` | **人类阅读版** | 单文件离线可开：总体结论 + **一键复制摘要/JSON/表格按钮** + SLA 标红 + 37 列并发梯度对比矩阵 + 失败分析 + 逐条失败请求明细（配置成本参数时自动附带收益矩阵章节） |
| `性能测试报告[-供应商].xlsx` | **交付归档版** | 指标交付表 + SLA 判定标准 Sheet（配置成本参数时自动追加带联动公式的 `收益参数`、`收益矩阵`、`收益明细` 三张表） |
| `env_info.json` | **环境快照** | `thvv/perf/results/env_info.json`：OS / CPU / 内存 / 磁盘 / GPU / 网络区域 / perf & eval 环境与数据集状态 |

中途中断后，已落盘的 `benchmark_data.db` 不会丢失，可补出全部报告：
```bash
yuanji-bench perf report \
  --run-dir thvv/perf/results/_group_<时间戳> \
  --model "你的模型名" \
  --summary-json thvv/perf/results/_group_<时间戳>/perf_summary.json
```

---

## 六、项目结构

```text
├── README.md / README_EN.md           # 中文 / 英文使用说明
├── SKILL.md                           # 标准 AI Agent Skill 规范
└── thvv/
    ├── quickstart.sh                  # 一键入口：setup / uninstall / bg / revenue / env-info / check / install / perf / eval
    ├── cli.py                         # 统一 Python CLI（支持 --url/--api-key/--model/--monthly-cost 等参数直传）
    ├── bg.sh                          # 后台压测/评测任务管理器（yuanji-bench-bg：start/status/logs/stop/stop-all）
    ├── configs/                       # env.example 配置模板（可选持久化配置 configs/.env）
    ├── perf/                          # 性能压测模块（运行于独立 .venv）
    │   ├── run.sh                     # check / bench / bench-all / scenarios / chat / code / agent / bench-swe / report / revenue
    │   ├── scenarios.json             # chat / code / agent 多轮高缓存命中 (>90%) 场景预设配置
    │   ├── datasets_clean/            # 9 档脱敏+前缀缓存压测数据集（1k~1m，Git LFS 托管）
    │   ├── scripts/
    │   │   ├── fetch_datasets.py      # 免 git-lfs 数据集下载与 SHA256 校验器（海外/国内通用）
    │   │   ├── fetch_swe_smith.py     # SWE-bench/SWE-smith-trajectories 分散采样与清洗器（免 Docker）
    │   │   ├── build_scenario_dataset.py # 按 scenarios.json 构建 chat/code/agent 高缓存多轮数据集
    │   │   ├── collect_env.py         # 机器硬件/GPU/网络区域/perf+eval 环境采集器
    │   │   ├── setup_tokenizer.py     # 自动识别海外 HuggingFace / 国内 ModelScope 的分词器下载器
    │   │   ├── calc_revenue.py        # 单机收益成本与保本折数测算引擎（联动公式 Excel + HTML + JSON）
    │   │   ├── gen_perf_dashboard.py  # HTML（含收益矩阵章节）+ perf_summary.json 报告生成器
    │   │   ├── gen_report_from_db.py  # Excel 指标报告生成器（含自动追加收益参数/矩阵/明细三表）
    │   │   ├── patch_cache_metrics.py # 流式 usage 缓存命中率重算
    │   │   ├── sla_eval.py            # 分桶 SLA 与准入判定
    │   │   └── warmup_short.py        # 预热阶段仅 prefill（max_tokens=1）补丁
    │   ├── 性能验收标准.xlsx
    │   └── results/                   # 压测产物与后台日志（已加入 .gitignore）
    └── eval/                          # 质量评测模块（18 个数据集，运行于独立 .venv-eval）
        ├── run.sh
        ├── requirements.txt           # 固定 evalscope==1.9.0
        ├── scripts/
        │   ├── fetch_eval_datasets.py # 质量评测核心数据集预下载（自动 HF / ModelScope 回退）
        │   ├── run_eval.py            # 通用评测引擎
        │   └── eval_report_v2.py      # 效果评测 HTML 报告生成器
        └── 效果验收标准.xlsx
```

---

## 七、常见问题与凭据安全

- **为什么同时装性能压测和质量评测不会依赖冲突？**
  `setup --all` 自动创建两套独立隔离虚拟环境：性能压测走 `.venv`（`evalscope[perf]` 最新版），质量评测走 `.venv-eval`（固定 `evalscope==1.9.0`），既互不干扰也不污染宿主机 SGLang / vLLM。
- **海外机器 vs 国内/国产机器网络适配**：`setup` 通过 `net_region.py` 自动并发测速 `modelscope.cn` 与 `huggingface.co`：国内环境自动切阿里云/清华/腾讯云 PyPI 镜像，Tokenizer、Eval 数据集与 SWE-smith 默认直走 **ModelScope**（并向 `evalscope` 传递本地缓存目录路径），性能数据集支持 `--ms-dataset-repo` / `--base-url` 与 4 线程并发下载；也可通过 `REGION=cn` / `--region cn` 显式指定。
- **凭据安全**：不要把真实 `API_KEY` 写入代码或提交到仓库；`configs/.env`、`results/`、`.venv*` 均已由 `.gitignore` 排除，报告生成时也会自动脱敏密钥字段。
