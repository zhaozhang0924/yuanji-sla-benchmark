#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""calc_revenue.py — 大模型单机收益成本与保本折数自动测算工具。

参考模板：B300单机收益表-GLM5.3.xlsx（三张联动工作表：收益参数 / 收益矩阵 / 收益明细）。

支持两种成本输入模式（二选一，单台月租金优先）：
  1. 直接输入单台月租金：--monthly-cost 50000（单位：元/台·月，即 5.00 万元/台·月）
  2. 按卡时价 × 汇率折算：--gpu-hourly-usd 6 --usd-cny-rate 6.69 --gpu-count 8 --monthly-hours 720

支持两种性能数据来源：
  1. 自动读取压测产物：--run-dir results/_group_<ts> 或 --summary-json <path>
  2. 手工指定实测指标：--qps 9.5612 --avg-input 33374 --avg-output 516 --cache-hit-rate 0.859

作为独立脚本运行：
  python3 scripts/calc_revenue.py \
      --run-dir results/_group_20261216-1000 \
      --model glm-5.3 \
      --monthly-cost 50000 --gpu-count 8 \
      --input-price 8 --cache-hit-price 2 --output-price 28 \
      --out results/单机收益矩阵报告.xlsx

同时也作为模块被 gen_report_from_db.py（写入 xlsx 三张收益 sheet）和
gen_perf_dashboard.py（写入 HTML 收益矩阵章节与 perf_summary.json）复用。
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import sqlite3
import sys
from html import escape as _html_escape
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

# ---------------------------------------------------------------------------
# 内置官方价格参考表（单位：元 / 百万 token，可通过 CLI 参数或环境变量任意覆盖）
# 字段：input（未命中输入）、cache_hit（缓存命中）、output（输出）、
#       cache_write_5m（5分钟缓存写入）、cache_write_1h（1小时缓存写入）、note
# ---------------------------------------------------------------------------
MODEL_PRICE_PRESETS: Dict[str, Dict[str, Any]] = {
    "glm-5.3": {
        "input": 8.0, "cache_hit": 2.0, "output": 28.0,
        "cache_write_5m": 8.0, "cache_write_1h": 8.0,
        "note": "GLM-5.3 官方价（参考 B300 单机收益模板）",
    },
    "glm-5.3-flash": {
        "input": 2.0, "cache_hit": 0.5, "output": 8.0,
        "cache_write_5m": 2.0, "cache_write_1h": 2.0,
        "note": "GLM-5.3-Flash 参考价（请以最新官网价为准，可 CLI 覆盖）",
    },
    "glm-5.4": {
        "input": 8.0, "cache_hit": 2.0, "output": 28.0,
        "cache_write_5m": 8.0, "cache_write_1h": 8.0,
        "note": "GLM-5.4 参考价（请以最新官网价为准，可 CLI 覆盖）",
    },
    "kimi-k3": {
        "input": 12.0, "cache_hit": 3.0, "output": 48.0,
        "cache_write_5m": 20.0, "cache_write_1h": 40.0,
        "note": "Kimi-K3 参考价（含 5m/1h 缓存写入价，可 CLI 覆盖）",
    },
    "kimi-k3.1-pro": {
        "input": 12.0, "cache_hit": 3.0, "output": 48.0,
        "cache_write_5m": 20.0, "cache_write_1h": 40.0,
        "note": "Kimi-K3.1-Pro 参考价（请以最新官网价为准，可 CLI 覆盖）",
    },
    "deepseek-v4.1-flash": {
        "input": 2.0, "cache_hit": 0.2, "output": 8.0,
        "cache_write_5m": 2.0, "cache_write_1h": 2.0,
        "note": "DeepSeek-V4.1-Flash 参考价（请以最新官网价为准，可 CLI 覆盖）",
    },
    "deepseek-v3": {
        "input": 2.0, "cache_hit": 0.5, "output": 8.0,
        "cache_write_5m": 2.0, "cache_write_1h": 2.0,
        "note": "DeepSeek-V3 参考价（可 CLI 覆盖）",
    },
    "minimax-m4": {
        "input": 4.0, "cache_hit": 1.0, "output": 16.0,
        "cache_write_5m": 4.0, "cache_write_1h": 4.0,
        "note": "MiniMax-M4 参考价（请以最新官网价为准，可 CLI 覆盖）",
    },
}

DEFAULT_LOAD_RATES: List[float] = [0.20, 0.25, 0.30, 0.35, 0.40, 0.45, 0.50, 0.60]
DEFAULT_DISCOUNTS: List[float] = [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0, 10.0]


def _norm_model_key(name: str) -> str:
    return re.sub(r"[\s_]+", "-", (name or "").strip().lower())


def lookup_price_preset(model_name: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    """按模型名匹配内置官方价参考表（先精确，再前缀/包含）。"""
    norm = _norm_model_key(model_name)
    if not norm:
        return None
    if norm in MODEL_PRICE_PRESETS:
        return norm, MODEL_PRICE_PRESETS[norm]
    # 常见别名
    if norm == "deepseek-flash":
        return "deepseek-v4.1-flash", MODEL_PRICE_PRESETS["deepseek-v4.1-flash"]
    # 按长度降序做包含匹配（避免 glm-5.3-flash 先命中 glm-5.3）
    for key in sorted(MODEL_PRICE_PRESETS.keys(), key=len, reverse=True):
        if key in norm:
            return key, MODEL_PRICE_PRESETS[key]
    return None


def _parse_float(raw: Any, default: Optional[float] = None) -> Optional[float]:
    if raw is None or raw == "":
        return default
    s = str(raw).strip()
    if not s:
        return default
    pct = s.endswith("%")
    if pct:
        s = s[:-1].strip()
    try:
        v = float(s)
    except ValueError:
        return default
    if pct:
        v /= 100.0
    return v


def _parse_ratio(raw: Any, default: float = 0.0) -> float:
    """支持 0.859 / 85.9% / 85.9（>1 自动按百分比除以 100）。"""
    v = _parse_float(raw, None)
    if v is None:
        return default
    if v > 1.0:
        v /= 100.0
    return max(0.0, min(1.0, v))


def _parse_num_list(raw: Any, default: Sequence[float], as_ratio: bool = False) -> List[float]:
    if not raw:
        return list(default)
    if isinstance(raw, (list, tuple)):
        vals = [float(x) for x in raw]
    else:
        tokens = [t for t in re.split(r"[\s,;]+", str(raw).strip()) if t]
        vals = []
        for t in tokens:
            v = _parse_ratio(t) if as_ratio else _parse_float(t)
            if v is not None:
                vals.append(v)
    return vals or list(default)


def revenue_config_from_env(
    model_name: str = "",
    overrides: Optional[Dict[str, Any]] = None,
) -> Optional[Dict[str, Any]]:
    """从环境变量与显式覆盖参数构建收益测算配置。

    只要设置了 MONTHLY_COST 或 GPU_HOURLY_USD（任一 > 0）即启用自动收益矩阵计算；
    未设置成本参数时返回 None（不强行生成无意义的 0 成本矩阵）。
    """
    ov = overrides or {}

    def _get(ov_key: str, env_key: str, default: Any = None) -> Any:
        val = ov.get(ov_key)
        if val is not None and val != "":
            return val
        ev = os.environ.get(env_key)
        if ev is not None and ev != "":
            return ev
        return default

    monthly_cost_cny = _parse_float(_get("monthly_cost", "MONTHLY_COST"), 0.0) or 0.0
    gpu_hourly_usd = _parse_float(_get("gpu_hourly_usd", "GPU_HOURLY_USD"), 0.0) or 0.0
    if monthly_cost_cny <= 0 and gpu_hourly_usd <= 0:
        return None

    usd_cny_rate = _parse_float(_get("usd_cny_rate", "USD_CNY_RATE"), 6.69) or 6.69
    gpu_count = int(_parse_float(_get("gpu_count", "GPU_COUNT"), 8) or 8)
    monthly_hours = _parse_float(_get("monthly_hours", "MONTHLY_HOURS"), 720.0) or 720.0
    machine_name = str(_get("machine_name", "MACHINE_NAME", "") or "").strip()

    preset_hit = lookup_price_preset(model_name)
    preset = preset_hit[1] if preset_hit else {}

    input_price = _parse_float(_get("input_price", "INPUT_PRICE"), preset.get("input"))
    cache_hit_price = _parse_float(_get("cache_hit_price", "CACHE_HIT_PRICE"), preset.get("cache_hit"))
    output_price = _parse_float(_get("output_price", "OUTPUT_PRICE"), preset.get("output"))

    # 如果用户既未传价格也没命中预设，无法计算收入，明确返回 None 并给出告警
    if input_price is None or output_price is None:
        print(
            f"[revenue][warn] 已设置成本参数，但未指定模型单价且模型 '{model_name}' 未命中内置价目表。"
            "请传入 --input-price / --cache-hit-price / --output-price（或设置 INPUT_PRICE / CACHE_HIT_PRICE / OUTPUT_PRICE）。",
            file=sys.stderr,
        )
        return None
    if cache_hit_price is None:
        cache_hit_price = round(input_price * 0.25, 4)

    cache_write_5m = _parse_float(
        _get("cache_write_5m_price", "CACHE_WRITE_5M_PRICE"),
        preset.get("cache_write_5m", input_price),
    )
    cache_write_1h = _parse_float(
        _get("cache_write_1h_price", "CACHE_WRITE_1H_PRICE"),
        preset.get("cache_write_1h", input_price),
    )
    cache_write_1h_ratio = _parse_ratio(
        _get("cache_write_1h_ratio", "CACHE_WRITE_1H_RATIO"),
        0.0,
    )
    cache_hit_override_raw = _get("cache_hit_rate_override", "CACHE_HIT_RATE_OVERRIDE")
    cache_hit_override = _parse_ratio(cache_hit_override_raw) if cache_hit_override_raw not in (None, "") else None

    load_rates = _parse_num_list(_get("load_rates", "REVENUE_LOAD_RATES"), DEFAULT_LOAD_RATES, as_ratio=True)
    discounts = _parse_num_list(_get("discounts", "REVENUE_DISCOUNTS"), DEFAULT_DISCOUNTS, as_ratio=False)

    price_source = (
        "自定义参数"
        if (_get("input_price", "INPUT_PRICE") is not None or _get("output_price", "OUTPUT_PRICE") is not None)
        else (preset.get("note") or f"内置预设 ({preset_hit[0]})")
    )

    return {
        "model": model_name or (preset_hit[0] if preset_hit else "unknown"),
        "machine_name": machine_name or f"{gpu_count}卡单机",
        "monthly_cost_cny": monthly_cost_cny,
        "gpu_hourly_usd": gpu_hourly_usd,
        "usd_cny_rate": usd_cny_rate,
        "gpu_count": max(1, gpu_count),
        "monthly_hours": monthly_hours,
        "monthly_seconds": 30 * 86400,
        "input_price": float(input_price),
        "cache_hit_price": float(cache_hit_price),
        "output_price": float(output_price),
        "cache_write_5m_price": float(cache_write_5m if cache_write_5m is not None else input_price),
        "cache_write_1h_price": float(cache_write_1h if cache_write_1h is not None else input_price),
        "cache_write_1h_ratio": float(cache_write_1h_ratio),
        "cache_hit_rate_override": cache_hit_override,
        "load_rates": load_rates,
        "discounts": discounts,
        "rev_bucket": str(_get("rev_bucket", "REV_BUCKET", "") or "").strip(),
        "rev_parallel": _parse_float(_get("rev_parallel", "REV_PARALLEL"), None),
        "price_source": price_source,
    }


def select_operating_point(
    points: Sequence[Dict[str, Any]],
    rev_bucket: str = "",
    rev_parallel: Optional[float] = None,
) -> Optional[Dict[str, Any]]:
    """从多个压测点（bucket × parallel）中选出收益测算基点。

    规则：
      1. 若显式指定 rev_bucket / rev_parallel，优先精确过滤；
      2. 在候选点中，优先选成功率 >= 99%（其次任意有成功请求的点）中 QPS 最高的点
         （若 QPS 缺失，用 Output TPS / Avg Completion Tokens 估算）。
    """
    valid = []
    for p in points:
        qps = p.get("qps")
        if (qps is None or qps <= 0) and p.get("output_tps") and p.get("avg_completion_tokens"):
            qps = float(p["output_tps"]) / max(float(p["avg_completion_tokens"]), 1.0)
        if not qps or qps <= 0:
            continue
        item = dict(p)
        item["qps"] = float(qps)
        valid.append(item)

    if not valid:
        return None

    candidates = valid
    if rev_bucket:
        matched = [x for x in candidates if str(x.get("bucket", "")).lower() == rev_bucket.lower()]
        if matched:
            candidates = matched
    if rev_parallel is not None:
        matched = [x for x in candidates if int(x.get("parallel") or 0) == int(rev_parallel)]
        if matched:
            candidates = matched

    healthy = [x for x in candidates if float(x.get("success_rate") or 0.0) >= 0.99]
    pool = healthy if healthy else candidates
    # 在健康点里选单机实测 QPS 最高（或若显式多档，选理论满载收益最高）
    return max(pool, key=lambda x: float(x["qps"]))


def compute_revenue_model(
    cfg: Dict[str, Any],
    avg_input_tokens: float,
    avg_output_tokens: float,
    cache_hit_ratio: float,
    qps: float,
    point_meta: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """按 B300单机收益表-GLM5.3.xlsx 同口径计算全部收益、成本与保本折数指标。"""
    hit = cfg["cache_hit_rate_override"] if cfg.get("cache_hit_rate_override") is not None else cache_hit_ratio
    hit = max(0.0, min(0.9999, float(hit or 0.0)))

    # 估算会话轮次（由命中率反推）：(1 + hit) / (1 - hit)
    est_turns = (1.0 + hit) / (1.0 - hit) if hit < 0.9999 else 10000.0
    # 缓存写入占未命中输入的比例（末轮不写）：(turns - 1) / turns
    write_ratio = (est_turns - 1.0) / est_turns if est_turns > 1.0 else 0.0

    # 单请求收入·官方价 100%（元）
    c_in = float(avg_input_tokens)
    c_out = float(avg_output_tokens)
    in_p = cfg["input_price"]
    hit_p = cfg["cache_hit_price"]
    out_p = cfg["output_price"]
    w5m = cfg["cache_write_5m_price"]
    w1h = cfg["cache_write_1h_price"]
    w1h_r = cfg["cache_write_1h_ratio"]

    uncached_in_unit = (1.0 - write_ratio) * in_p + write_ratio * ((1.0 - w1h_r) * w5m + w1h_r * w1h)
    rev_per_req_cny = (c_in * (1.0 - hit) * uncached_in_unit + c_in * hit * hit_p + c_out * out_p) / 1_000_000.0

    # 成本
    gpu_count = cfg["gpu_count"]
    monthly_hours = cfg["monthly_hours"]
    monthly_seconds = cfg["monthly_seconds"]
    gpu_hourly_cny = cfg["gpu_hourly_usd"] * cfg["usd_cny_rate"]
    if cfg["monthly_cost_cny"] > 0:
        monthly_cost_wan = cfg["monthly_cost_cny"] / 10_000.0
        effective_gpu_hourly_cny = cfg["monthly_cost_cny"] / (gpu_count * monthly_hours)
        cost_mode = "direct_monthly"
    else:
        monthly_cost_wan = gpu_count * monthly_hours * gpu_hourly_cny / 10_000.0
        effective_gpu_hourly_cny = gpu_hourly_cny
        cost_mode = "gpu_hourly_usd"

    per_gpu_monthly_cost_wan = monthly_cost_wan / gpu_count

    # 满负载月请求量（万次/台）与满负载月收入（万元/台）
    full_load_req_wan = float(qps) * monthly_seconds / 10_000.0
    full_load_rev_wan = full_load_req_wan * rev_per_req_cny

    load_rates = list(cfg["load_rates"])
    discounts = list(cfg["discounts"])

    # 收益矩阵：折扣 × 负载率 → 月利润（万元/台·月）
    profit_matrix: Dict[str, Dict[str, float]] = {}
    for d in discounts:
        d_key = f"{d:g}折"
        profit_matrix[d_key] = {}
        for lr in load_rates:
            lr_key = f"{lr * 100:g}%"
            profit_wan = full_load_rev_wan * lr * (d / 10.0) - monthly_cost_wan
            profit_matrix[d_key][lr_key] = round(profit_wan, 4)

    # 各负载率下的保本折扣（折）：10 * 月租金 / (满载月收 * 负载率)
    breakeven_discount_by_load: Dict[str, Optional[float]] = {}
    for lr in load_rates:
        lr_key = f"{lr * 100:g}%"
        denom = full_load_rev_wan * lr
        breakeven_discount_by_load[lr_key] = round(10.0 * monthly_cost_wan / denom, 4) if denom > 0 else None

    # 各折扣下的保本负载率：月租金 / (满载月收 * 折扣/10)
    breakeven_load_by_discount: Dict[str, Optional[float]] = {}
    for d in discounts:
        d_key = f"{d:g}折"
        denom = full_load_rev_wan * (d / 10.0)
        breakeven_load_by_discount[d_key] = round(monthly_cost_wan / denom, 6) if denom > 0 else None

    # 收益明细表
    details: List[Dict[str, Any]] = []
    for lr in load_rates:
        req_wan = full_load_req_wan * lr
        for d in discounts:
            req_rev = rev_per_req_cny * (d / 10.0)
            rev_wan = req_wan * req_rev
            profit_wan = rev_wan - monthly_cost_wan
            per_gpu_profit = profit_wan / gpu_count
            margin = (profit_wan / rev_wan) if rev_wan > 0 else None
            details.append({
                "model": cfg["model"],
                "load_rate": lr,
                "discount": d,
                "rev_per_req_cny": round(req_rev, 6),
                "monthly_req_wan": round(req_wan, 4),
                "monthly_rev_wan": round(rev_wan, 4),
                "monthly_cost_wan": round(monthly_cost_wan, 4),
                "monthly_profit_wan": round(profit_wan, 4),
                "per_gpu_monthly_profit_wan": round(per_gpu_profit, 4),
                "profit_margin": round(margin, 6) if margin is not None else None,
            })

    return {
        "model": cfg["model"],
        "machine_name": cfg["machine_name"],
        "cost_mode": cost_mode,
        "selected_point": point_meta or {},
        "inputs": {
            "avg_input_tokens": round(c_in, 2),
            "avg_output_tokens": round(c_out, 2),
            "cache_hit_ratio": round(hit, 6),
            "qps": round(float(qps), 6),
            "monthly_cost_cny": round(cfg["monthly_cost_cny"], 2),
            "gpu_hourly_usd": cfg["gpu_hourly_usd"],
            "usd_cny_rate": cfg["usd_cny_rate"],
            "gpu_count": gpu_count,
            "monthly_hours": monthly_hours,
            "monthly_seconds": monthly_seconds,
            "input_price": in_p,
            "cache_hit_price": hit_p,
            "output_price": out_p,
            "cache_write_5m_price": w5m,
            "cache_write_1h_price": w1h,
            "cache_write_1h_ratio": w1h_r,
            "price_source": cfg["price_source"],
        },
        "derived": {
            "est_session_turns": round(est_turns, 4),
            "cache_write_ratio_of_miss": round(write_ratio, 6),
            "rev_per_req_official_cny": round(rev_per_req_cny, 6),
            "gpu_hourly_cny": round(effective_gpu_hourly_cny, 4),
            "monthly_cost_wan": round(monthly_cost_wan, 6),
            "per_gpu_monthly_cost_wan": round(per_gpu_monthly_cost_wan, 6),
            "full_load_monthly_req_wan": round(full_load_req_wan, 4),
            "full_load_monthly_rev_wan": round(full_load_rev_wan, 4),
        },
        "load_rates": load_rates,
        "discounts": discounts,
        "profit_matrix_wan": profit_matrix,
        "breakeven_discount_by_load": breakeven_discount_by_load,
        "breakeven_load_by_discount": breakeven_load_by_discount,
        "details": details,
    }


# ---------------------------------------------------------------------------
# Excel 三表写入（完全参照 B300单机收益表-GLM5.3.xlsx 风格与动态公式）
# ---------------------------------------------------------------------------
def append_revenue_sheets(
    wb: Any,
    rev: Dict[str, Any],
    param_sheet_name: str = "收益参数",
    matrix_sheet_name: str = "收益矩阵",
    detail_sheet_name: str = "收益明细",
) -> None:
    """向 openpyxl Workbook 追加「收益参数」「收益矩阵」「收益明细」三张联动公式工作表。"""
    from openpyxl.formatting.rule import CellIsRule
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    inp = rev["inputs"]
    model = rev["model"]
    machine = rev["machine_name"]
    load_rates = rev["load_rates"]
    discounts = rev["discounts"]
    point = rev.get("selected_point") or {}

    # 风格定义（与 B300单机收益表-GLM5.3.xlsx 对齐）
    title_font = Font(name="Microsoft YaHei", size=14, bold=True, color="1F2937")
    sub_font = Font(name="Microsoft YaHei", size=10, color="4B5563")
    sec_font = Font(name="Microsoft YaHei", size=10, bold=True, color="FFFFFF")
    sec_fill = PatternFill("solid", fgColor="C00000")
    hdr_font = Font(name="Microsoft YaHei", size=10, bold=True, color="FFFFFF")
    hdr_fill = PatternFill("solid", fgColor="8E98A5")
    lbl_font = Font(name="Microsoft YaHei", size=10, bold=False, color="111827")
    lbl_fill = PatternFill("solid", fgColor="D9DCE1")
    yellow_fill = PatternFill("solid", fgColor="FFD966")
    cream_fill = PatternFill("solid", fgColor="FFF6E0")
    val_font = Font(name="Microsoft YaHei", size=10, color="111827")
    bold_font = Font(name="Microsoft YaHei", size=10, bold=True, color="111827")
    note_font = Font(name="Microsoft YaHei", size=9, color="6B7280")

    pos_fill = PatternFill("solid", fgColor="E8F5E9")
    pos_font = Font(name="Microsoft YaHei", size=10, color="1B5E20")
    neg_fill = PatternFill("solid", fgColor="FFEBEE")
    neg_font = Font(name="Microsoft YaHei", size=10, bold=True, color="B71C1C")

    thin = Side(style="thin", color="D1D5DB")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)

    # ── 1. 收益参数 Sheet ──
    ws_p = wb.create_sheet(param_sheet_name)
    ws_p["A1"] = f"{machine} 单机收益测算 · 参数"
    ws_p["A1"].font = title_font
    ws_p["A2"] = f"黄色/浅黄单元格可直接在 Excel 中修改，「{matrix_sheet_name}」「{detail_sheet_name}」全表自动联动；金额单位：元 / 万元"
    ws_p["A2"].font = sub_font

    def _sec(ws, row: int, text: str, max_col: int = 4) -> None:
        ws.cell(row, 2, text).font = sec_font
        for c in range(2, max_col + 1):
            ws.cell(row, c).fill = sec_fill

    def _kv(ws, row: int, label: str, value: Any, fmt: str = "General",
            fill=None, note: str = "", bold: bool = False) -> None:
        c_l = ws.cell(row, 2, label)
        c_l.font = bold_font if bold else lbl_font
        c_l.fill = lbl_fill
        c_l.border = border
        c_l.alignment = Alignment(vertical="center")

        c_v = ws.cell(row, 3, value)
        c_v.font = bold_font if bold else val_font
        if fill is not None:
            c_v.fill = fill
        c_v.number_format = fmt
        c_v.border = border
        c_v.alignment = Alignment(horizontal="right", vertical="center")

        if note:
            c_n = ws.cell(row, 4, note)
            c_n.font = note_font
            c_n.alignment = Alignment(vertical="center", wrap_text=True)

    _sec(ws_p, 4, "全局成本参数（改这里全表联动）")
    _kv(ws_p, 5, "单台月租金直接输入（元/台·月，>0 时优先）", inp["monthly_cost_cny"],
        "#,##0.00", yellow_fill, "例：50000 表示 5 万元/台·月；填 0 时自动改按下方「卡时价 × 汇率」计算")
    _kv(ws_p, 6, "汇率（人民币/美元）", inp["usd_cny_rate"],
        "0.0000", yellow_fill, "按卡时价计费时生效；可按结算汇率修改")
    _kv(ws_p, 7, "单卡小时价（美元/卡·小时）", inp["gpu_hourly_usd"],
        "0.00", yellow_fill, "单台月租金直接输入为 0 时生效")

    _sec(ws_p, 9, "模型与官方价格（元/百万 token）")
    _kv(ws_p, 10, "模型", model, "@", cream_fill, inp.get("price_source") or "")
    _kv(ws_p, 11, "输入（未命中）单价", inp["input_price"], "0.00", cream_fill)
    _kv(ws_p, 12, "缓存命中单价", inp["cache_hit_price"], "0.00", cream_fill)
    _kv(ws_p, 13, "输出单价", inp["output_price"], "0.00", cream_fill)
    _kv(ws_p, 14, "缓存写入单价·5 分钟（元/百万 token）", inp["cache_write_5m_price"],
        "0.00", cream_fill, "缓存存储免费时与输入单价相同")
    _kv(ws_p, 15, "缓存写入单价·1 小时（元/百万 token）", inp["cache_write_1h_price"],
        "0.00", cream_fill, "1 小时缓存写入溢价；默认 0% 占比")
    _kv(ws_p, 16, "写入采用 1 小时缓存的比例", inp["cache_write_1h_ratio"],
        "0%", cream_fill, "默认 0% 按 5 分钟写入；改为 100% 查看 1 小时缓存口径")

    point_note = ""
    if point:
        b = point.get("bucket", "-")
        p = point.get("parallel", "-")
        ttft = point.get("ttft_avg_s")
        tpot = point.get("itl_avg_s") or point.get("tpot_avg_s")
        sr = point.get("success_rate")
        parts = [f"压测点: bucket={b}, C={p}"]
        if sr is not None:
            parts.append(f"成功率={sr*100:.1f}%")
        if ttft is not None:
            parts.append(f"Avg TTFT={ttft:.2f}s")
        if tpot is not None:
            parts.append(f"Avg ITL={tpot*1000:.1f}ms")
        point_note = "；".join(parts)

    _sec(ws_p, 18, f"请求负载与单机能力（{machine} 实测）")
    _kv(ws_p, 19, "平均输入（token）", inp["avg_input_tokens"], "#,##0", cream_fill, point_note)
    _kv(ws_p, 20, "缓存命中率", inp["cache_hit_ratio"], "0.0%", cream_fill,
        "来自实测 usage 统计或 --cache-hit-rate-override")
    _kv(ws_p, 21, "平均输出（token）", inp["avg_output_tokens"], "#,##0", cream_fill)
    _kv(ws_p, 22, f"单机（{inp['gpu_count']} 卡）实测 QPS（req/s）", inp["qps"],
        "0.0000", cream_fill, "实测吞吐：成功请求数 / 总耗时(s)")

    _sec(ws_p, 24, "机台与时间口径")
    _kv(ws_p, 25, "每台卡数", inp["gpu_count"], "0", cream_fill)
    _kv(ws_p, 26, "每月小时数", inp["monthly_hours"], "0", cream_fill, "30 天 = 720 小时")
    _kv(ws_p, 27, "每月秒数", "=30*86400", "#,##0", None, "30 天")

    _sec(ws_p, 29, "由参数推出（全自动公式）")
    _kv(ws_p, 30, "估算会话轮次（由命中率反推）", "=IF(C20>=0.9999,10000,(1+C20)/(1-C20))", "0.0")
    _kv(ws_p, 31, "缓存写入占未命中输入的比例（末轮不写）", "=IF(C30<=1,0,(C30-1)/C30)", "0.0%")
    _kv(
        ws_p, 32, "单请求收入·官方价 100%（元）",
        "=(C19*(1-C20)*((1-C31)*C11+C31*((1-C16)*C14+C16*C15))+C19*C20*C12+C21*C13)/1000000",
        "0.0000", bold=True,
    )
    _kv(ws_p, 33, "等效卡时成本（元/卡·小时）", "=IF(C5>0,C5/(C25*C26),C7*C6)", "0.00")
    _kv(ws_p, 34, "单台月租金（万元）", "=IF(C5>0,C5/10000,C25*C26*(C7*C6)/10000)", "0.00", bold=True)
    _kv(ws_p, 35, "单卡月租金（万元）", "=C34/C25", "0.00")
    _kv(ws_p, 36, "满负载月请求量（万次/台）", "=C22*C27/10000", "#,##0", bold=True)

    ws_p.column_dimensions["A"].width = 4
    ws_p.column_dimensions["B"].width = 44
    ws_p.column_dimensions["C"].width = 18
    ws_p.column_dimensions["D"].width = 58

    # ── 2. 收益矩阵 Sheet ──
    ws_m = wb.create_sheet(matrix_sheet_name)
    p_ref = f"'{param_sheet_name}'"
    n_loads = len(load_rates)
    n_discs = len(discounts)
    last_col_idx = 2 + n_loads
    last_col_letter = get_column_letter(last_col_idx)

    ws_m["A1"] = f"{machine} 单机收益矩阵：{model} × 负载率 × 售价折扣"
    ws_m["A1"].font = title_font
    ws_m["A2"] = (
        f"月利润 = 满负载月请求量 × 负载率 × 单请求收入（官方价）× 折扣 − 月租金；"
        f"单位：万元 / 台·月（每台 {inp['gpu_count']} 卡）"
    )
    ws_m["A2"].font = sub_font

    _sec(ws_m, 4, f"1、{model}", max_col=last_col_idx)
    _kv(ws_m, 5, "单请求收入·官方价（元）", f"={p_ref}!$C$32", "0.0000")
    _kv(ws_m, 6, "单台月租金（万元）", f"={p_ref}!$C$34", "0.00", bold=True)
    _kv(ws_m, 7, "单卡月租金（万元）", f"={p_ref}!$C$35", "0.00")
    _kv(ws_m, 8, "满负载月请求量（万次/台）", f"={p_ref}!$C$36", "#,##0")
    _kv(ws_m, 9, "满负载月收入·官方价 100%（万元/台）", f"={p_ref}!$C$36*{p_ref}!$C$32", "#,##0.0", bold=True)

    # 矩阵表头（Row 11）
    hdr_row = 11
    c_corner = ws_m.cell(hdr_row, 2, "折扣（折）＼ 负载率")
    c_corner.font = hdr_font
    c_corner.fill = hdr_fill
    c_corner.alignment = Alignment(horizontal="center", vertical="center")
    c_corner.border = border
    for j, lr in enumerate(load_rates, start=3):
        cell = ws_m.cell(hdr_row, j, lr)
        cell.font = hdr_font
        cell.fill = hdr_fill
        cell.number_format = "0%"
        cell.alignment = Alignment(horizontal="center", vertical="center")
        cell.border = border

    # 矩阵数据行（折扣）
    mat_start_row = hdr_row + 1
    for i, d in enumerate(discounts):
        r = mat_start_row + i
        c_d = ws_m.cell(r, 2, d)
        c_d.font = bold_font
        c_d.fill = lbl_fill
        c_d.number_format = '0.0 "折"'
        c_d.alignment = Alignment(horizontal="center", vertical="center")
        c_d.border = border
        for j in range(3, last_col_idx + 1):
            col_l = get_column_letter(j)
            cell = ws_m.cell(r, j, f"=$C$9*{col_l}${hdr_row}*$B{r}/10-$C$6")
            cell.font = val_font
            cell.number_format = '#,##0.0;-#,##0.0'
            cell.alignment = Alignment(horizontal="right", vertical="center")
            cell.border = border
    mat_end_row = mat_start_row + n_discs - 1

    # 条件格式：亏损标红，盈利标绿
    mat_range = f"C{mat_start_row}:{last_col_letter}{mat_end_row}"
    ws_m.conditional_formatting.add(
        mat_range, CellIsRule(operator="lessThan", formula=["0"], fill=neg_fill, font=neg_font)
    )
    ws_m.conditional_formatting.add(
        mat_range, CellIsRule(operator="greaterThanOrEqual", formula=["0"], fill=pos_fill, font=pos_font)
    )

    # 各负载率下的保本折扣（折）
    be_disc_row = mat_end_row + 1
    c_bd_lbl = ws_m.cell(be_disc_row, 2, "各负载率下的保本折扣（折）")
    c_bd_lbl.font = bold_font
    c_bd_lbl.fill = lbl_fill
    c_bd_lbl.border = border
    for j in range(3, last_col_idx + 1):
        col_l = get_column_letter(j)
        cell = ws_m.cell(be_disc_row, j, f"=IF($C$9*{col_l}${hdr_row}>0,10*$C$6/($C$9*{col_l}${hdr_row}),0)")
        cell.font = bold_font
        cell.fill = cream_fill
        cell.number_format = '0.00 "折"'
        cell.alignment = Alignment(horizontal="right", vertical="center")
        cell.border = border

    # 各折扣下的保本负载率
    be_title_row = be_disc_row + 1
    ws_m.cell(be_title_row, 2, "各折扣下的保本负载率（见下行）").font = sub_font

    be_hdr_row = be_title_row + 1
    be_val_row = be_hdr_row + 1
    c_bh = ws_m.cell(be_hdr_row, 2, "折扣（折）")
    c_bh.font = hdr_font
    c_bh.fill = hdr_fill
    c_bh.alignment = Alignment(horizontal="center", vertical="center")
    c_bh.border = border
    c_bv = ws_m.cell(be_val_row, 2, "保本负载率")
    c_bv.font = bold_font
    c_bv.fill = lbl_fill
    c_bv.border = border

    for idx_d, d in enumerate(discounts, start=3):
        col_l = get_column_letter(idx_d)
        ch = ws_m.cell(be_hdr_row, idx_d, d)
        ch.font = hdr_font
        ch.fill = hdr_fill
        ch.number_format = '0.0 "折"'
        ch.alignment = Alignment(horizontal="center", vertical="center")
        ch.border = border

        cv = ws_m.cell(be_val_row, idx_d, f"=IF($C$9*{col_l}{be_hdr_row}>0,$C$6/($C$9*{col_l}{be_hdr_row}/10),0)")
        cv.font = bold_font
        cv.number_format = "0.0%"
        cv.alignment = Alignment(horizontal="right", vertical="center")
        cv.border = border

    ws_m.column_dimensions["A"].width = 4
    ws_m.column_dimensions["B"].width = 34
    for j in range(3, max(last_col_idx, 2 + n_discs) + 1):
        ws_m.column_dimensions[get_column_letter(j)].width = 13

    # ── 3. 收益明细 Sheet ──
    ws_d = wb.create_sheet(detail_sheet_name)
    d_headers = [
        "模型", "负载率", "折扣（折）", "单请求收入（元）", "月请求量（万次/台）",
        "月收入（万元/台）", "月租金（万元/台）", "月利润（万元/台）", "单卡月利润（万元）", "利润率",
    ]
    for c, h in enumerate(d_headers, start=1):
        cell = ws_d.cell(1, c, h)
        cell.font = sec_font
        cell.fill = sec_fill
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = border

    row_i = 2
    for lr in load_rates:
        for d in discounts:
            ws_d.cell(row_i, 1, model).font = val_font
            c_lr = ws_d.cell(row_i, 2, lr)
            c_lr.number_format = "0%"
            c_dc = ws_d.cell(row_i, 3, d)
            c_dc.number_format = '0.0 "折"'
            c_rq = ws_d.cell(row_i, 4, f"={p_ref}!$C$32*C{row_i}/10")
            c_rq.number_format = "0.0000"
            c_cnt = ws_d.cell(row_i, 5, f"={p_ref}!$C$36*B{row_i}")
            c_cnt.number_format = "#,##0"
            c_rev = ws_d.cell(row_i, 6, f"=E{row_i}*D{row_i}")
            c_rev.number_format = "#,##0.0"
            c_cost = ws_d.cell(row_i, 7, f"={p_ref}!$C$34")
            c_cost.number_format = "0.00"
            c_prof = ws_d.cell(row_i, 8, f"=F{row_i}-G{row_i}")
            c_prof.number_format = "#,##0.0;-#,##0.0"
            c_gprof = ws_d.cell(row_i, 9, f"=H{row_i}/{p_ref}!$C$25")
            c_gprof.number_format = "0.00;-0.00"
            c_mgn = ws_d.cell(row_i, 10, f"=IF(F{row_i}>0,H{row_i}/F{row_i},0)")
            c_mgn.number_format = "0.0%"
            for c in range(1, 11):
                cell = ws_d.cell(row_i, c)
                cell.border = border
                if c >= 2:
                    cell.alignment = Alignment(horizontal="right", vertical="center")
            row_i += 1

    if row_i > 2:
        prof_range = f"H2:H{row_i - 1}"
        ws_d.conditional_formatting.add(
            prof_range, CellIsRule(operator="lessThan", formula=["0"], fill=neg_fill, font=neg_font)
        )
        ws_d.conditional_formatting.add(
            prof_range, CellIsRule(operator="greaterThanOrEqual", formula=["0"], fill=pos_fill, font=pos_font)
        )

    d_widths = [18, 10, 11, 16, 18, 16, 16, 16, 16, 11]
    for c, w in enumerate(d_widths, start=1):
        ws_d.column_dimensions[get_column_letter(c)].width = w
    ws_d.freeze_panes = "A2"


# ---------------------------------------------------------------------------
# HTML 收益矩阵章节渲染（嵌入 性能测试报告.html）
# ---------------------------------------------------------------------------
def render_revenue_html_section(rev: Dict[str, Any], chapter_num: str = "五") -> str:
    """渲染可嵌入 性能测试报告.html 的「单机收益成本与保本折数矩阵」HTML 片段。"""
    inp = rev["inputs"]
    der = rev["derived"]
    load_rates = rev["load_rates"]
    discounts = rev["discounts"]
    mat = rev["profit_matrix_wan"]
    be_disc = rev["breakeven_discount_by_load"]
    be_load = rev["breakeven_load_by_discount"]
    pt = rev.get("selected_point") or {}

    be_30 = be_disc.get("30%")
    be_50 = be_disc.get("50%")
    pt_desc = (
        f"基点: bucket={pt.get('bucket', '-')} / 并发={pt.get('parallel', '-')} / "
        f"QPS={inp['qps']:.4f} req/s / Avg In={inp['avg_input_tokens']:,.0f} / "
        f"Avg Out={inp['avg_output_tokens']:,.0f} / 缓存命中={inp['cache_hit_ratio']*100:.1f}%"
    )
    price_desc = (
        f"官方价(元/百万token): 输入={inp['input_price']:g} ｜ 缓存命中={inp['cache_hit_price']:g} ｜ "
        f"输出={inp['output_price']:g}（{_html_escape(str(inp.get('price_source') or ''))}）"
    )

    out = [
        f"<h2>{chapter_num}、单机收益成本与保本折数矩阵</h2>",
        f'<p class="meta">机型 <strong>{_html_escape(rev["machine_name"])}</strong> '
        f"（{inp['gpu_count']} 卡）｜ 模型 <strong>{_html_escape(rev['model'])}</strong> ｜ "
        f"{_html_escape(pt_desc)}<br>{price_desc}</p>",
        '<div class="grid">',
        f'  <div class="card info"><div class="lbl">单台月租金</div><div class="val">{der["monthly_cost_wan"]:.2f} 万元</div></div>',
        f'  <div class="card info"><div class="lbl">单请求官方收入</div><div class="val">{der["rev_per_req_official_cny"]:.4f} 元</div></div>',
        f'  <div class="card info"><div class="lbl">满负载月收入(10折)</div><div class="val">{der["full_load_monthly_rev_wan"]:.1f} 万元</div></div>',
        f'  <div class="card {"ok" if (be_30 or 99) <= 10 else "warn"}"><div class="lbl">30% 负载保本折数</div>'
        f'<div class="val">{f"{be_30:.2f} 折" if be_30 is not None else "-"}</div></div>',
        f'  <div class="card {"ok" if (be_50 or 99) <= 10 else "warn"}"><div class="lbl">50% 负载保本折数</div>'
        f'<div class="val">{f"{be_50:.2f} 折" if be_50 is not None else "-"}</div></div>',
        "</div>",
        '<p class="meta">月利润 = 满负载月请求量 × 负载率 × 单请求收入(官方价) × 折扣 − 月租金；单位：<strong>万元 / 台·月</strong>（绿色盈利，红色亏损）</p>',
        '<div class="table-wrap"><table><thead><tr><th>折扣（折）＼ 负载率</th>',
    ]
    for lr in load_rates:
        out.append(f"<th>{lr*100:g}%</th>")
    out.append("</tr></thead><tbody>")

    for d in discounts:
        d_key = f"{d:g}折"
        out.append(f"<tr><td>{d:.1f} 折</td>")
        for lr in load_rates:
            lr_key = f"{lr*100:g}%"
            v = mat[d_key][lr_key]
            cls = "good" if v >= 0 else "bad"
            bg = "#f0fdf4" if v >= 0 else "#fff1f2"
            out.append(f'<td class="{cls}" style="background:{bg}">{v:,.1f}</td>')
        out.append("</tr>")

    # 各负载率下保本折数行
    out.append('<tr style="background:#fffbeb"><td><strong>各负载率保本折扣</strong></td>')
    for lr in load_rates:
        lr_key = f"{lr*100:g}%"
        bd = be_disc.get(lr_key)
        txt = f"{bd:.2f} 折" if bd is not None else "-"
        cls = "good" if (bd is not None and bd <= 10.0) else "bad"
        out.append(f'<td class="{cls}"><strong>{txt}</strong></td>')
    out.append("</tr></tbody></table></div>")

    # 各折扣下保本负载率表
    out.append('<h3>各折扣下的保本负载率</h3><div class="table-wrap"><table><thead><tr><th>折扣（折）</th>')
    for d in discounts:
        out.append(f"<th>{d:.1f} 折</th>")
    out.append("</tr></thead><tbody><tr><td><strong>保本负载率</strong></td>")
    for d in discounts:
        d_key = f"{d:g}折"
        bl = be_load.get(d_key)
        txt = f"{bl*100:.1f}%" if bl is not None else "-"
        cls = "good" if (bl is not None and bl <= 0.6) else ("bad" if (bl is not None and bl > 1.0) else "")
        out.append(f'<td class="{cls}"><strong>{txt}</strong></td>')
    out.append("</tr></tbody></table></div>")
    return "\n".join(out)


# ---------------------------------------------------------------------------
# 从压测目录 / benchmark_data.db / perf_summary.json 加载压测点
# ---------------------------------------------------------------------------
def load_points_from_summary_json(path: Path) -> Tuple[str, List[Dict[str, Any]]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    model = data.get("admission_model") or data.get("model") or ""
    pts: List[Dict[str, Any]] = []
    for r in data.get("results") or []:
        pts.append({
            "bucket": r.get("bucket"),
            "parallel": r.get("parallel"),
            "success_rate": r.get("success_rate"),
            "avg_prompt_tokens": r.get("avg_prompt_tokens"),
            "avg_completion_tokens": r.get("avg_completion_tokens"),
            "cache_hit_ratio": r.get("cache_hit_ratio") or 0.0,
            "output_tps": r.get("output_tps"),
            "qps": r.get("qps"),
            "ttft_avg_s": r.get("ttft_avg_s"),
            "itl_avg_s": r.get("itl_avg_s"),
        })
    return model, pts


def load_points_from_run_dir(run_dir: Path) -> Tuple[str, List[Dict[str, Any]]]:
    """扫描 run_dir 下的 perf_summary.json 或 benchmark_data.db 提取压测点。"""
    sj = run_dir / "perf_summary.json"
    if sj.is_file():
        model, pts = load_points_from_summary_json(sj)
        # 若 perf_summary.json 里已有 qps 字段直接用，否则继续扫 db 拿精确 qps
        if pts and any(p.get("qps") for p in pts):
            return model, pts

    pts: List[Dict[str, Any]] = []
    detected_model = ""
    for root, _dirs, files in os.walk(str(run_dir), followlinks=True):
        if "benchmark_data.db" not in files:
            continue
        db_path = Path(root) / "benchmark_data.db"
        rel = str(db_path)
        m_b = re.search(r"perf-([0-9a-zA-Z]+)-", rel)
        m_p = re.search(r"parallel_(\d+)", rel)
        bucket = m_b.group(1) if m_b else "unknown"
        parallel = int(m_p.group(1)) if m_p else 1

        try:
            conn = sqlite3.connect(str(db_path))
            conn.row_factory = sqlite3.Row
            rows = [dict(r) for r in conn.execute("SELECT * FROM result").fetchall()]
            conn.close()
        except Exception:
            continue
        if not rows:
            continue
        succ = [r for r in rows if int(r.get("success") or 0) == 1]
        if not succ:
            continue

        # 模型名探测
        if not detected_model:
            try:
                req = json.loads(succ[0].get("request") or "{}")
                detected_model = req.get("model") or ""
            except Exception:
                pass

        starts = [float(r["start_time"]) for r in succ if r.get("start_time") is not None]
        ends = []
        for r in succ:
            if r.get("completed_time") is not None:
                ends.append(float(r["completed_time"]))
            elif r.get("start_time") is not None and r.get("latency") is not None:
                ends.append(float(r["start_time"]) + float(r["latency"]))
        elapsed = (max(ends) - min(starts)) if (starts and ends) else 0.0
        qps = len(succ) / elapsed if elapsed > 0 else 0.0
        in_toks = [float(r["prompt_tokens"]) for r in succ if r.get("prompt_tokens") is not None]
        out_toks = [float(r["completion_tokens"]) for r in succ if r.get("completion_tokens") is not None]
        ttfts = [float(r["first_chunk_latency"]) for r in succ if r.get("first_chunk_latency") is not None]

        hit_ratio = 0.0
        bs_path = db_path.parent / "benchmark_summary.json"
        if bs_path.is_file():
            try:
                bs = json.loads(bs_path.read_text(encoding="utf-8"))
                hp = bs.get("KV Cache Hit Rate (%)")
                if hp is not None:
                    hit_ratio = float(hp) / 100.0
            except Exception:
                pass

        pts.append({
            "bucket": bucket,
            "parallel": parallel,
            "success_rate": len(succ) / len(rows),
            "avg_prompt_tokens": sum(in_toks) / len(in_toks) if in_toks else 0.0,
            "avg_completion_tokens": sum(out_toks) / len(out_toks) if out_toks else 0.0,
            "cache_hit_ratio": hit_ratio,
            "output_tps": (sum(out_toks) / elapsed) if elapsed > 0 else 0.0,
            "qps": qps,
            "ttft_avg_s": sum(ttfts) / len(ttfts) if ttfts else None,
        })
    return detected_model, pts


# ---------------------------------------------------------------------------
# 终端清晰打印（收益矩阵 + 保本折数表）
# ---------------------------------------------------------------------------
def print_revenue_table(rev: Dict[str, Any]) -> None:
    inp = rev["inputs"]
    der = rev["derived"]
    load_rates = rev["load_rates"]
    discounts = rev["discounts"]
    mat = rev["profit_matrix_wan"]
    be_disc = rev["breakeven_discount_by_load"]
    be_load = rev["breakeven_load_by_discount"]

    print("==========================================================================")
    print(f"  {rev['machine_name']} 单机收益成本与保本折数测算 — {rev['model']}")
    print("==========================================================================")
    print(f"  输入/命中/输出官方价 : {inp['input_price']:g} / {inp['cache_hit_price']:g} / {inp['output_price']:g} 元/百万token")
    print(f"  单机实测能力         : QPS={inp['qps']:.4f} req/s | Avg In={inp['avg_input_tokens']:,.0f} | Avg Out={inp['avg_output_tokens']:,.0f} | 命中率={inp['cache_hit_ratio']*100:.1f}%")
    print(f"  单台月租金 ({inp['gpu_count']}卡)     : {der['monthly_cost_wan']:.2f} 万元/台·月 (单卡 {der['per_gpu_monthly_cost_wan']:.2f} 万元/月, 等效 {der['gpu_hourly_cny']:.2f} 元/卡·时)")
    print(f"  单请求官方价收入     : {der['rev_per_req_official_cny']:.4f} 元/次 (估算会话轮次 {der['est_session_turns']:.1f})")
    print(f"  满负载月请求 / 收入  : {der['full_load_monthly_req_wan']:,.0f} 万次/台·月 | {der['full_load_monthly_rev_wan']:,.1f} 万元/台·月 (官方10折)")
    print("")
    print("【月利润矩阵（万元 / 台·月）】")
    hdr = f"{'折扣 \\ 负载率':<12}" + "".join(f"{f'{lr*100:g}%':>9}" for lr in load_rates)
    print(hdr)
    print("-" * len(hdr))
    for d in discounts:
        d_key = f"{d:g}折"
        row = f"{f'{d:.1f} 折':<12}" + "".join(f"{mat[d_key][f'{lr*100:g}%']:>9.1f}" for lr in load_rates)
        print(row)
    print("-" * len(hdr))
    be_cells = []
    for lr in load_rates:
        val = be_disc.get(f"{lr*100:g}%")
        be_cells.append(f"{val:.2f}" if val is not None else "-")
    be_row = f"{'保本折数(折)':<12}" + "".join(f"{c:>9}" for c in be_cells)
    print(be_row)
    print("")
    print("【各折扣下的保本负载率】")
    bl_items = []
    for d in discounts:
        val = be_load.get(f"{d:g}折")
        txt = f"{val*100:.1f}%" if val is not None else "-"
        bl_items.append(f"{d:g}折:{txt}")
    print("  " + "  ".join(bl_items))


def main() -> int:
    ap = argparse.ArgumentParser(
        description="大模型单机收益成本与保本折数自动测算（参考 B300单机收益表 模板）"
    )
    # 压测来源
    ap.add_argument("--run-dir", default="", help="压测结果目录（如 thvv/perf/results/_group_<ts>）")
    ap.add_argument("--summary-json", default="", help="已有 perf_summary.json 路径")
    ap.add_argument("--rev-bucket", default="", help="从多档压测结果中指定某一档位（如 32k）")
    ap.add_argument("--rev-parallel", type=int, default=None, help="从压测结果中指定某一并发数（如 64）")
    # 手工实测指标（无 run-dir 时必填，有 run-dir 时可覆盖）
    ap.add_argument("--qps", type=float, default=None, help="单机实测 QPS（req/s）")
    ap.add_argument("--avg-input", type=float, default=None, help="平均输入 token 数")
    ap.add_argument("--avg-output", type=float, default=None, help="平均输出 token 数")
    ap.add_argument("--cache-hit-rate", default=None, help="缓存命中率（0.859 或 85.9%%）")
    # 成本与定价参数
    ap.add_argument("--model", default="", help="模型名（如 glm-5.3 / deepseek-v4.1-flash）")
    ap.add_argument("--machine-name", default="", help="机型名称（如 B300 / H200 / RTX-PRO-6000）")
    ap.add_argument("--monthly-cost", type=float, default=None, help="单台月租金（元/台·月，如 50000；设置后优先于卡时价）")
    ap.add_argument("--gpu-hourly-usd", type=float, default=None, help="单卡小时价（美元/卡·小时，如 6）")
    ap.add_argument("--usd-cny-rate", type=float, default=None, help="汇率（人民币/美元，默认 6.69）")
    ap.add_argument("--gpu-count", type=int, default=None, help="每台卡数（默认 8）")
    ap.add_argument("--monthly-hours", type=float, default=None, help="每月小时数（默认 720）")
    ap.add_argument("--input-price", type=float, default=None, help="输入（未命中）官方单价（元/百万 token）")
    ap.add_argument("--cache-hit-price", type=float, default=None, help="缓存命中官方单价（元/百万 token）")
    ap.add_argument("--output-price", type=float, default=None, help="输出官方单价（元/百万 token）")
    ap.add_argument("--cache-write-5m-price", type=float, default=None, help="5分钟缓存写入单价（默认等于输入单价）")
    ap.add_argument("--cache-write-1h-price", type=float, default=None, help="1小时缓存写入单价（默认等于输入单价）")
    ap.add_argument("--cache-write-1h-ratio", default=None, help="1小时缓存写入占比（默认 0）")
    ap.add_argument("--load-rates", default="", help="负载率列表（默认 '20%% 25%% 30%% 35%% 40%% 45%% 50%% 60%%'）")
    ap.add_argument("--discounts", default="", help="折扣列表（默认 '1 2 3 4 5 6 7 8 9 10'）")
    # 输出
    ap.add_argument("--out", default="", help="输出 Excel 路径（默认不写或写到 <run-dir>/单机收益矩阵报告.xlsx）")
    ap.add_argument("--json-out", default="", help="可选：输出结构化 JSON 路径")
    ap.add_argument("--no-xlsx", action="store_true", help="仅终端打印，不生成 Excel")
    args = ap.parse_args()

    detected_model = ""
    selected: Optional[Dict[str, Any]] = None
    if args.summary_json:
        detected_model, pts = load_points_from_summary_json(Path(args.summary_json))
        selected = select_operating_point(pts, args.rev_bucket, args.rev_parallel)
    elif args.run_dir:
        detected_model, pts = load_points_from_run_dir(Path(args.run_dir))
        selected = select_operating_point(pts, args.rev_bucket, args.rev_parallel)

    model_name = args.model or detected_model or os.environ.get("MODEL_NAME", "")
    overrides = {
        "machine_name": args.machine_name,
        "monthly_cost": args.monthly_cost,
        "gpu_hourly_usd": args.gpu_hourly_usd,
        "usd_cny_rate": args.usd_cny_rate,
        "gpu_count": args.gpu_count,
        "monthly_hours": args.monthly_hours,
        "input_price": args.input_price,
        "cache_hit_price": args.cache_hit_price,
        "output_price": args.output_price,
        "cache_write_5m_price": args.cache_write_5m_price,
        "cache_write_1h_price": args.cache_write_1h_price,
        "cache_write_1h_ratio": args.cache_write_1h_ratio,
        "cache_hit_rate_override": args.cache_hit_rate,
        "load_rates": args.load_rates,
        "discounts": args.discounts,
        "rev_bucket": args.rev_bucket,
        "rev_parallel": args.rev_parallel,
    }
    cfg = revenue_config_from_env(model_name=model_name, overrides=overrides)
    if cfg is None:
        raise SystemExit(
            "[fail] 请至少指定成本参数（--monthly-cost 如 50000，或 --gpu-hourly-usd 如 6）"
            "以及模型价格（--input-price / --cache-hit-price / --output-price，或指定内置模型名）。"
        )

    qps = args.qps if args.qps is not None else (selected["qps"] if selected else None)
    avg_in = args.avg_input if args.avg_input is not None else (selected["avg_prompt_tokens"] if selected else None)
    avg_out = args.avg_output if args.avg_output is not None else (selected["avg_completion_tokens"] if selected else None)
    hit = _parse_ratio(args.cache_hit_rate) if args.cache_hit_rate is not None else (
        float(selected.get("cache_hit_ratio") or 0.0) if selected else 0.0
    )

    if qps is None or avg_in is None or avg_out is None:
        raise SystemExit(
            "[fail] 缺少性能实测指标：请传入 --run-dir / --summary-json，"
            "或手工指定 --qps / --avg-input / --avg-output。"
        )

    rev = compute_revenue_model(cfg, avg_in, avg_out, hit, qps, point_meta=selected)
    print_revenue_table(rev)

    if not args.no_xlsx:
        from openpyxl import Workbook

        out_xlsx = args.out
        if not out_xlsx:
            base = Path(args.run_dir) if args.run_dir else Path(".")
            safe_m = re.sub(r'[/\\:*?"<>|\s]+', "-", rev["model"]).strip("-") or "model"
            out_xlsx = str(base / f"单机收益矩阵报告-{safe_m}.xlsx")
        wb = Workbook()
        wb.remove(wb.active)
        append_revenue_sheets(wb, rev, param_sheet_name="参数", matrix_sheet_name="收益矩阵", detail_sheet_name="收益明细")
        Path(out_xlsx).parent.mkdir(parents=True, exist_ok=True)
        wb.save(out_xlsx)
        print(f"\n✅ 收益矩阵 Excel 已生成: {os.path.abspath(out_xlsx)}")

    if args.json_out:
        p_j = Path(args.json_out)
        p_j.parent.mkdir(parents=True, exist_ok=True)
        p_j.write_text(json.dumps(rev, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"✅ 收益测算 JSON 已生成: {p_j.resolve()}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
