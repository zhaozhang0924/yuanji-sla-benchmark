# WebUI 通用模型「负载 × 折扣」收益矩阵工具设计文档

> **目标**：在 WebUI 平台上建设一个模型无关的通用收益与保本折数测算工具。用户仅需输入核心 **7 个参数**（吞吐 3 项 + 单价 3 项 + 月成本 1 项），或一键导入 `yuanji-bench` 压测结果，即可实时生成当前模型的**「负载率 × 售价折扣」收益矩阵报告**，并支持导出与 `B300单机收益表-GLM5.3.xlsx` 同口径的联动公式 Excel。

---

## 1. 系统定位与核心链路

```mermaid
flowchart LR
    A["输入源 A: 手工填 7 个核心参数"] --> C["统一归一化层<br/>(TPS / 命中率 / 单价 / 月成本)"]
    B["输入源 B: 一键导入 yuanji-bench<br/>perf_summary.json 压测点"] --> C
    P["预设库<br/>模型官方价 / 机型成本"] --> C
    C --> D["核心测算引擎<br/>(前端实时计算 / 后端同构校验)"]
    D --> E["WebUI 报告展示<br/>KPI 卡片 + 负载×折扣热力矩阵 + 明细表"]
    D --> F["交付导出<br/>3-Sheet 联动公式 Excel / JSON"]
```

- **计算口径单一事实源**：与仓库现有 [calc_revenue.py](../thvv/perf/scripts/calc_revenue.py) 及参考模板 `B300单机收益表-GLM5.3.xlsx` 保持 100% 数值一致。
- **零延迟交互**：核心公式为纯四则运算，前端本地实时计算（改任一输入框毫秒级刷新矩阵），后端仅承担预设存储、压测记录读取和公式化 Excel 导出。

---

## 2. 请求参数设计

### 2.1 核心 7 个必填参数（主表单直接展示）

| 分组 | 参数名 | 类型 | 单位 | 校验规则 | 说明 |
|---|---|---|---|---|---|
| **性能侧 (3)** | `input_throughput` | number | `tokens/s` 或 `tokens/min` | `> 0` | 单机满负载输入吞吐（由 `throughput_unit` 决定是 `tps` 还是 `tpm`，默认 `tps`） |
| | `output_throughput` | number | `tokens/s` 或 `tokens/min` | `> 0` | 单机满负载输出吞吐（`Output TPS` 或 `Output TPM`） |
| | `cache_hit_rate` | number | `0 ~ 1`（UI 显示 `%`） | `0 <= h < 1` | 缓存命中率（例：`0.859` 表示 `85.9%`） |
| **价格侧 (3)** | `input_price` | number | `元 / 百万 token` | `>= 0` | 输入（未命中）官方单价（选模型预设自动回填，可随时改） |
| | `cache_hit_price` | number | `元 / 百万 token` | `>= 0` | 缓存命中官方单价 |
| | `output_price` | number | `元 / 百万 token` | `>= 0` | 输出官方单价 |
| **成本侧 (1)** | `monthly_cost_cny` | number | `元 / 台·月` | `> 0`（包月模式） | 单台机器月成本（例：`50000` 表示 5 万元/台·月） |

> **为什么不需要 `QPS` 和单请求长度？**
> 满负载月收入本质上只取决于单位时间处理的输入/输出 token 总量与命中率：`QPS × Avg_In = Input TPS`，`QPS × Avg_Out = Output TPS`。`QPS` 与单请求长度在计算月收入、月利润、保本折数和保本负载率时完全抵消，大幅简化了通用表单。

### 2.2 可折叠高阶参数（均提供默认值）

| 分组 | 参数名 | 类型 | 默认值 | 说明 |
|---|---|---|---|---|
| **标识与单位** | `model_name` | string | `"未命名模型"` | 报告标题与预设匹配用 |
| | `machine_name` | string | `"单机"` | 机型标注（如 `B300×8`、`RTX PRO 6000`） |
| | `throughput_unit` | `"tps" \| "tpm"` | `"tps"` | 吞吐单位切换（`tpm` 自动除以 60 转为 `tps`） |
| | `price_currency` | `"CNY" \| "USD"` | `"CNY"` | 模型定价币种（选 `USD` 时自动乘以 `usd_cny_rate`） |
| **卡时成本模式** | `cost_mode` | `"monthly" \| "hourly_usd"` | `"monthly"` | 切到 `hourly_usd` 时用下方 4 项自动算出 `monthly_cost_cny` |
| | `gpu_hourly_usd` | number | `0` | 单卡小时价（美元/卡·小时，如 `6.0`） |
| | `usd_cny_rate` | number | `6.69` | 人民币/美元汇率 |
| | `gpu_count` | int | `8` | 每台卡数（用于计算单卡月租金与单卡月利润） |
| | `monthly_hours` | number | `720` | 每月小时数（30 天 = 720h） |
| **缓存写入溢价** | `cache_write_5m_price` | number \| null | `= input_price` | 5 分钟缓存写入单价（元/百万 token，Kimi/Claude 等适用） |
| | `cache_write_1h_price` | number \| null | `= input_price` | 1 小时缓存写入单价（元/百万 token） |
| | `cache_write_1h_ratio` | number | `0` | 缓存写入采用 1 小时档的比例（`0 ~ 1`） |
| **矩阵维度** | `load_rates` | number[] | `[0.20, 0.25, 0.30, 0.35, 0.40, 0.45, 0.50, 0.60]` | 矩阵横轴：负载率梯度 |
| | `discounts` | number[] | `[1, 2, 3, 4, 5, 6, 7, 8, 9, 10]` | 矩阵纵轴：售价折扣（单位：折，支持小数如 `1.5`） |
| | `days_per_month` | int | `30` | 统计周期天数（默认 30 天 = `2,592,000` 秒） |
| **压测元数据** | `source_meta` | object \| null | `null` | 从 `yuanji-bench` 导入时附带的 `{run_id, bucket, parallel, ttft_avg_s, itl_avg_s, sla_pass}`，仅作标注展示 |

### 2.3 从 `yuanji-bench` 压测产物一键导入映射

当用户在 WebUI 选择一次历史压测（`perf_summary.json`）及某个 `(bucket, parallel)` 压测点时，前端按以下映射自动回填主表单：

| `perf_summary.json` 字段 | 映射到本工具参数 | 备注 |
|---|---|---|
| `results[i].input_tpm` | `input_throughput` (`unit="tpm"`) | 或 `/ 60` 填入 `tps` |
| `results[i].output_tps` | `output_throughput` (`unit="tps"`) | 也可用 `output_tpm` |
| `results[i].cache_hit_ratio` | `cache_hit_rate` | 若网关未返回 usage 导致为 `0`，提示用户可手动填入口径命中率 |
| `model` / `admission_model` | `model_name` | 自动命中模型价目预设表并回填 3 个单价 |
| `bucket` / `parallel` / `ttft_avg_s` / `sla_pass` | `source_meta` | 报告顶部标注该基点是否通过 SLA |

---

## 3. 核心计算模型与数学公式

### 3.1 参数归一化

1. **吞吐归一化（tokens/s）**：
   $$T_{\text{in}} = \begin{cases} \text{input\_throughput} & (\text{unit}=\text{tps}) \\ \text{input\_throughput} / 60 & (\text{unit}=\text{tpm}) \end{cases}, \qquad T_{\text{out}} = \begin{cases} \text{output\_throughput} & (\text{unit}=\text{tps}) \\ \text{output\_throughput} / 60 & (\text{unit}=\text{tpm}) \end{cases}$$
2. **价格币种归一化（元/百万 token）**：若 `price_currency == "USD"`，所有单价统一乘 `usd_cny_rate`。
3. **周期秒数**：$S = \text{days\_per\_month} \times 86400$（默认 $2{,}592{,}000$ 秒）。
4. **单台月租金（万元/台·月）**：
   $$C_{\text{month}} = \begin{cases} \dfrac{\text{monthly\_cost\_cny}}{10^4} & (\text{cost\_mode}=\text{monthly}) \\[8pt] \dfrac{\text{gpu\_count} \times \text{monthly\_hours} \times \text{gpu\_hourly\_usd} \times \text{usd\_cny\_rate}}{10^4} & (\text{cost\_mode}=\text{hourly\_usd}) \end{cases}$$
   $$\text{单卡月租金（万元）} = \frac{C_{\text{month}}}{\text{gpu\_count}}$$

### 3.2 满负载月收入计算（兼容标准定价与缓存写入溢价）

设缓存命中率为 $h \in [0, 0.9999]$：

1. **缓存写入占未命中输入的比例**（由命中率反推会话轮次 $N = \frac{1+h}{1-h}$，末轮不写）：
   $$w = \frac{N - 1}{N} = \frac{2h}{1 + h}$$
   > 当 `cache_write_5m_price == input_price` 且 `cache_write_1h_ratio == 0`（GLM / DeepSeek / Qwen / MiniMax 等绝大多数场景）时，未命中综合单价退化为 $P_{\text{miss}} = P_{\text{in}}$，无需关心 $w$。
2. **未命中输入综合单价**：
   $$P_{\text{miss}} = (1 - w)\cdot P_{\text{in}} + w\cdot\big((1 - r_{1h})\cdot P_{w5m} + r_{1h}\cdot P_{w1h}\big)$$
3. **满负载月总输入 / 输出 token（百万 token / 台·月）**：
   $$M_{\text{in}} = \frac{T_{\text{in}} \times S}{10^6}, \qquad M_{\text{out}} = \frac{T_{\text{out}} \times S}{10^6}$$
4. **满负载月收入·官方 10 折（万元 / 台·月）**：
   $$R_{\text{full}} = \frac{M_{\text{in}} \cdot \big((1 - h)\cdot P_{\text{miss}} + h \cdot P_{\text{hit}}\big) + M_{\text{out}} \cdot P_{\text{out}}}{10^4}$$

### 3.3 负载 × 折扣矩阵与保本指标

对任意负载率 $L \in \text{load\_rates}$ 与折扣 $D \in \text{discounts}$（单位：折，10 折 = 原价）：

- **月收入（万元/台·月）**：
  $$\text{Rev}(L, D) = R_{\text{full}} \times L \times \frac{D}{10}$$
- **月利润（万元/台·月）**：
  $$\text{Profit}(L, D) = \text{Rev}(L, D) - C_{\text{month}}$$
- **单卡月利润（万元/卡·月）**：
  $$\text{Profit}_{\text{gpu}}(L, D) = \frac{\text{Profit}(L, D)}{\text{gpu\_count}}$$
- **利润率**：
  $$\text{Margin}(L, D) = \begin{cases} \dfrac{\text{Profit}(L, D)}{\text{Rev}(L, D)} & (\text{Rev}(L, D) > 0) \\ \text{null} & (\text{否则}) \end{cases}$$
- **负载率 $L$ 下的保本折数（折）**：
  $$D_{\text{be}}(L) = \frac{10 \cdot C_{\text{month}}}{R_{\text{full}} \cdot L}$$
- **折扣 $D$ 折下的保本负载率**：
  $$L_{\text{be}}(D) = \frac{C_{\text{month}}}{R_{\text{full}} \cdot (D / 10)}$$

### 3.4 数值验算样例（对齐 `B300单机收益表-GLM5.3.xlsx`）

- 输入：`Input TPS = 319,095.49`（即 `33374 × 9.5612`）、`Output TPS = 4,933.58`（即 `516 × 9.5612`）、`h = 85.9%`、`P_in = 8`、`P_hit = 2`、`P_out = 28`、`月成本 = 23.12064 万元`（`$6 × 6.69 × 8 × 720`）
- 输出校验：
  - 满载月输入：`827,095.5 百万 token`，满载月输出：`12,787.8 百万 token`
  - 满载月收入 $R_{\text{full}}$：**`271.20 万元/台·月`**（与原表 `271.1973` 完全一致）
  - 20% / 30% / 50% 负载保本折数：**`4.26 折` / `2.84 折` / `1.71 折`**（完全一致）
  - 3 折 / 5 折保本负载率：**`28.4%` / `17.1%`**（完全一致）
- 若改按国内月成本 `50000 元/台·月`（`5.00 万元`）：
  - 20% / 30% / 50% 负载保本折数降为：**`0.92 折` / `0.61 折` / `0.37 折`**；3 折保本负载率仅 **`6.1%`**。

---

## 4. WebUI 界面与矩阵报告设计

### 4.1 页面布局（左右分栏，参数改动右侧实时刷新）

```text
+----------------------------------+------------------------------------------------------+
| 左侧：参数配置区 (360px 固定宽)   | 右侧：模型「负载 × 折扣」收益矩阵报告 (自适应)        |
|----------------------------------|------------------------------------------------------|
| [选择模型预设 ▼] [导入压测点]     | 标题: <机型> · <模型名> 收益与保本折数报告             |
|                                  | 标签: [SLA 达标] [32k / C=64] [导出 Excel] [复制JSON] |
| ── 1. 性能吞吐 ──                 |                                                      |
| Input TPS/TPM   [ 319095 ] [TPS▼]| ┌──────────┐ ┌──────────┐ ┌──────────┐ ┌──────────┐  |
| Output TPS/TPM  [   4934 ] [TPS▼]| │单台月租金│ │满载月收入│ │30%保本折 │ │50%保本折 │  |
| 缓存命中率 (%)  [   85.9 ]       | │ 5.00 万  │ │ 271.2 万 │ │ 0.61 折  │ │ 0.37 折  │  |
|                                  | └──────────┘ └──────────┘ └──────────┘ └──────────┘  |
| ── 2. 官方定价 (元/百万token) ──  |                                                      |
| 输入单价        [   8.00 ]       | 【一、负载 × 折扣 月利润矩阵（万元 / 台·月）】        |
| 缓存命中单价    [   2.00 ]       |  折扣\负载 |  20% |  25% |  30% | ... |  50% |  60%  |
| 输出单价        [  28.00 ]       |  1.0 折    | +0.4 | +1.8 | +3.1 | ... | +8.6 | +11.3 |
|                                  |  ...       |  ... |  ... |  ... | ... |  ... |  ...  |
| ── 3. 机器成本 ──                 |  保本折数  | 0.92 | 0.74 | 0.61 | ... | 0.37 |  0.31 |
| (●) 包月租金  ( ) 按卡时价        |                                                      |
| 单台月租金(元)  [  50000 ]       | 【二、各折扣下的保本负载率】                          |
| 每台卡数        [      8 ]       |  1折: 18.4% | 2折: 9.2% | 3折: 6.1% | ... | 10折:1.8%|
|                                  |                                                      |
| ▸ 高级设置（缓存写入/矩阵梯度）   | 【三、收益明细表（可切换 Tab：单台利润 / 单卡利润 / 利润率）】|
| [保存为方案] [加入对比]           |  负载率 | 折扣 | 月收入 | 月成本 | 月利润 | 单卡利润 | 利润率 |
+----------------------------------+------------------------------------------------------+
```

### 4.2 视觉与交互规范

1. **热力着色规则**：
   - `月利润 < 0`：淡红底 `#FFF1F2` + 深红加粗字 `#B91C1C`（一眼看出亏损区）。
   - `月利润 >= 0`：按盈利幅度梯度淡绿底 `#F0FDF4` → `#DCFCE7` + 深绿字 `#15803D`。
   - **保本折数行**置底高亮（暖黄底 `#FFFBEB`）；若保本折数 `> 10 折`（即使不打折也无法回本），标红提示。
2. **矩阵指标切换器**：收益矩阵上方提供 3 态切换胶囊，不增加页面复杂度即可查看 3 种视角：
   - `单台月利润（万元）`（默认）
   - `单卡月利润（万元）`
   - `毛利率（%）`
3. **输入/输出贡献拆解条**：在 KPI 卡片下方增加一条简洁的收入构成进度条（`未命中输入占比 %` / `缓存命中输入占比 %` / `输出占比 %`），帮助业务快速判断收益主要靠输出还是靠输入。
4. **多方案对比（二期增强）**：点击「加入对比」可将当前配置快照加入对比栏，同屏对比不同模型（如 GLM-5.3 vs DeepSeek-V4.1）或不同卡型（如 B300 vs H200 vs RTX PRO 6000）在 30%/50% 负载下的保本折数与单卡月利润。

---

## 5. API 接口契约

### 5.1 测算接口：`POST /api/v1/revenue/calculate`

**Request Body（最简 7 参数即可调用）：**

```json
{
  "model_name": "GLM-5.3",
  "machine_name": "RTX-PRO-6000-8x",
  "throughput_unit": "tps",
  "input_throughput": 319095.49,
  "output_throughput": 4933.58,
  "cache_hit_rate": 0.859,
  "price_currency": "CNY",
  "input_price": 8.0,
  "cache_hit_price": 2.0,
  "output_price": 28.0,
  "cost_mode": "monthly",
  "monthly_cost_cny": 50000,
  "gpu_count": 8
}
```

**Response Body：**

```json
{
  "model_name": "GLM-5.3",
  "machine_name": "RTX-PRO-6000-8x",
  "normalized_inputs": {
    "input_tps": 319095.49,
    "output_tps": 4933.58,
    "cache_hit_rate": 0.859,
    "input_price_cny": 8.0,
    "cache_hit_price_cny": 2.0,
    "output_price_cny": 28.0,
    "gpu_count": 8,
    "days_per_month": 30
  },
  "summary": {
    "monthly_cost_wan": 5.0,
    "per_gpu_monthly_cost_wan": 0.625,
    "full_load_monthly_input_mtok": 827095.51,
    "full_load_monthly_output_mtok": 12787.84,
    "full_load_monthly_rev_wan": 271.1973,
    "revenue_share": {
      "input_miss_ratio": 0.3442,
      "input_hit_ratio": 0.5239,
      "output_ratio": 0.1319
    },
    "breakeven_discount_30pct": 0.6146,
    "breakeven_discount_50pct": 0.3687
  },
  "matrix": {
    "load_rates": [0.2, 0.25, 0.3, 0.35, 0.4, 0.45, 0.5, 0.6],
    "discounts": [1, 2, 3, 4, 5, 6, 7, 8, 9, 10],
    "profit_wan": {
      "1折": {"20%": 0.4239, "25%": 1.7799, "30%": 3.1359, "50%": 8.5599, "60%": 11.2718},
      "3折": {"20%": 11.2718, "25%": 15.3398, "30%": 19.4078, "50%": 35.6796, "60%": 43.8155}
    },
    "breakeven_discount_by_load": {
      "20%": 0.9218, "25%": 0.7375, "30%": 0.6146, "35%": 0.5268,
      "40%": 0.4609, "45%": 0.4097, "50%": 0.3687, "60%": 0.3073
    },
    "breakeven_load_by_discount": {
      "1折": 0.1844, "2折": 0.0922, "3折": 0.0615, "5折": 0.0369, "10折": 0.0184
    }
  },
  "details": [
    {
      "load_rate": 0.3,
      "discount": 3,
      "monthly_input_mtok": 248128.65,
      "monthly_output_mtok": 3836.35,
      "monthly_rev_wan": 24.4078,
      "monthly_cost_wan": 5.0,
      "monthly_profit_wan": 19.4078,
      "per_gpu_monthly_profit_wan": 2.426,
      "profit_margin": 0.7951
    }
  ]
}
```

### 5.2 配套薄接口

| 接口 | 方法 | 作用 |
|---|---|---|
| `/api/v1/revenue/export-xlsx` | `POST` | 入参与 `/calculate` 相同，后端调用 Python `openpyxl` 生成带动态公式的 3-Sheet Excel（`参数` / `收益矩阵` / `收益明细`）并返回文件流 |
| `/api/v1/revenue/presets` | `GET / POST / PUT / DELETE` | 管理「模型官方价目预设」与「常用机型成本预设」 |
| `/api/v1/perf/runs/{run_id}/points` | `GET` | 读取指定压测任务的 `perf_summary.json`，返回可选 `(bucket, parallel)` 列表供 WebUI 下拉一键导入 |
| `/api/v1/revenue/snapshots` | `GET / POST / DELETE` | 保存/分享测算快照，支撑多模型/多机型横向对比 |

---

## 6. 数据表设计（极简 2 张表）

```sql
-- 1. 模型官方价目与机型成本预设表
CREATE TABLE revenue_presets (
    id              BIGSERIAL PRIMARY KEY,
    preset_type     VARCHAR(16) NOT NULL,        -- 'model_price' | 'machine_cost'
    name            VARCHAR(128) NOT NULL UNIQUE,
    payload_json    JSONB NOT NULL,              -- 单价或成本配置 JSON
    note            TEXT DEFAULT '',
    updated_at      TIMESTAMPTZ DEFAULT NOW()
);

-- 2. 收益测算方案快照表（用于归档、分享链接与多方案对比）
CREATE TABLE revenue_snapshots (
    id              BIGSERIAL PRIMARY KEY,
    title           VARCHAR(256) NOT NULL,
    model_name      VARCHAR(128) NOT NULL,
    machine_name    VARCHAR(128) DEFAULT '',
    perf_run_id     VARCHAR(128) DEFAULT NULL,   -- 可选关联压测任务 ID
    request_json    JSONB NOT NULL,              -- 完整请求参数
    summary_json    JSONB NOT NULL,              -- 摘要指标（便于列表页直接排序对比）
    created_by      VARCHAR(64) DEFAULT '',
    created_at      TIMESTAMPTZ DEFAULT NOW()
);
```

---

## 7. 边界条件与异常校验

| 场景 | 处理方式 |
|---|---|
| `cache_hit_rate = 0` | 合法，全部输入按 `input_price` 计费，$w = 0$，避免除零 |
| `cache_hit_rate >= 1`（输入 100%） | 表单限制上限 `99.9%`（或截断到 `0.9999`），防止 $1 - h = 0$ 导致轮次溢出 |
| `input_throughput = 0` 且 `output_throughput = 0` | 表单拦截；后端返回 400（至少一项吞吐 > 0） |
| `full_load_monthly_rev_wan == 0` | 保本折数与保本负载率返回 `null`，前端显示 `-` |
| 保本折数 `> 10` 或保本负载率 `> 100%` | 正常输出真实数值并标红提示「当前单机吞吐/定价下无法回本」 |
| 网关未上报 `cached_tokens` | 导入压测点时若检测到 `cache_hit_ratio == 0`，弹出轻量提示「实测未返回缓存字段，请按业务口径补充命中率」 |

---

## 8. 研发落地排期建议

| 阶段 | 交付内容 | 预计工作量 |
|---|---|---|
| **Phase 1（MVP）** | 7 参数表单 + 前端实时计算引擎 + KPI 卡片 + `负载×折扣` 热力矩阵 + 保本折数/保本负载率 + 导出 3-Sheet 公式 Excel | **1.5 ~ 2 人天** |
| **Phase 2（平台联动）** | 模型价目/机型预设库 CRUD + 一键导入 `yuanji-bench` `perf_summary.json` 压测点 + 切换并发点联动 | **1 ~ 1.5 人天** |
| **Phase 3（对比增强）** | 方案快照保存、多模型/多机型横向对比表、收入构成拆解条 | **1 ~ 1.5 人天** |
