#!/usr/bin/env python3
"""按场景预设 (chat / code / agent) 构建高缓存命中 (>90%) 的多轮压测数据集。

设计原理（复用 build_hot_dataset.py 的 128-token 块对齐 + 全局去重思想）:
  每条多轮会话 = [
      {"role": "system",    "content": system_prompt + shared_prefix(C0)},
      {"role": "user",      "content": delta_1},
      {"role": "assistant", "content": placeholder_or_ref},
      {"role": "user",      "content": delta_2},
      ...
  ]
  - 4 组共享底盘前缀 C0 (对齐 128-token 块) 按会话行轮转排列，配合 warmup_num=8 (4x2 轮)
    预热后，首轮即可直接命中 C0，后续轮次持续增量命中前文 KV Cache。
  - 每轮新增 delta 按唯一块顺序游标抽取，避免跨会话重复块导致命中率失真。
  - 默认参数集中定义在 thvv/perf/scenarios.json，确保 chat / code / agent 均可稳定 >90%。

用法:
  python3 thvv/perf/scripts/build_scenario_dataset.py --scenario code --count 16
  python3 thvv/perf/scripts/build_scenario_dataset.py --scenario chat --count 20
  python3 thvv/perf/scripts/build_scenario_dataset.py --scenario all
"""

from __future__ import annotations

import argparse
import glob
import hashlib
import json
import os
import random
import sys
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

HERE = os.path.dirname(os.path.abspath(__file__))
PERF_DIR = os.path.dirname(HERE)
SCENARIOS_PATH = os.path.join(PERF_DIR, "scenarios.json")
DEFAULT_OUT_DIR = os.path.join(PERF_DIR, "datasets_scenario")
DEFAULT_SWE_FILE = os.path.join(PERF_DIR, "datasets_swe", "swe_smith_xml.jsonl")
DEFAULT_CLEAN_DIR = os.path.join(PERF_DIR, "datasets_clean")
CACHE_DIR = os.path.join(PERF_DIR, ".cache")

sys.path.insert(0, HERE)
try:
    from sanitize_dataset import SpanFinder, load_words, mask_obj  # type: ignore
except Exception:
    SpanFinder = None
    load_words = None
    mask_obj = None


def is_lfs_pointer(path: str) -> bool:
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            first = f.readline()
        return first.startswith("version https://git-lfs.github.com/spec/v1")
    except Exception:
        return True


def make_token_counter(tokenizer_name: str, is_zh: bool) -> Tuple[Callable[[str], int], str]:
    if tokenizer_name:
        # 优先解析本地缓存（含 ModelScope 与 HF 缓存），避免国内机器再次直连 HuggingFace
        local_dir = None
        try:
            from setup_tokenizer import find_cached_tokenizer_dir, resolve_local_tokenizer_dir  # type: ignore

            local_dir = find_cached_tokenizer_dir(tokenizer_name) or resolve_local_tokenizer_dir(tokenizer_name, quiet=True)
        except Exception:
            local_dir = None

        target = local_dir or tokenizer_name
        for mod_name in ("transformers", "modelscope"):
            try:
                mod = __import__(mod_name)
                tk = mod.AutoTokenizer.from_pretrained(
                    target,
                    trust_remote_code=True,
                    local_files_only=bool(local_dir),
                )
                src_tag = "local" if local_dir else mod_name
                return (lambda s: len(tk.encode(s, add_special_tokens=False))), f"{src_tag}:{tokenizer_name}"
            except Exception:
                continue
    # 无 transformers/tokenizer 时的校准粗估（中文 ~1.6 chars/tok，英文代码 ~3.6 chars/tok）
    ratio = 1.6 if is_zh else 3.6
    return (lambda s: max(1, int(round(len(s) / ratio))) if s else 0), f"approx:{ratio}chars/tok"


def chunk_texts_to_blocks(
    texts: List[str],
    count_tok: Callable[[str], int],
    block_tokens: int = 128,
    is_zh: bool = False,
) -> Tuple[List[str], List[int]]:
    """按近似 block_tokens 切片并做 MD5 去重，保持语义可读性。"""
    char_per_tok = 1.6 if is_zh else 3.6
    target_chars = max(80, int(block_tokens * char_per_tok))
    seen = set()
    blocks: List[str] = []
    toks: List[int] = []

    for raw in texts:
        text = raw.strip()
        if not text:
            continue
        pos = 0
        n = len(text)
        while pos < n:
            end = min(pos + target_chars, n)
            # 尽量落在换行/空格/句号边界，避免截断单词
            if end < n:
                cut = max(
                    text.rfind("\n", pos + int(target_chars * 0.6), end),
                    text.rfind(" ", pos + int(target_chars * 0.7), end),
                    text.rfind("。", pos + int(target_chars * 0.6), end),
                )
                if cut > pos:
                    end = cut + 1
            piece = text[pos:end].strip()
            pos = end
            if len(piece) < max(20, int(target_chars * 0.25)):
                continue
            h = hashlib.md5(piece.encode("utf-8")).hexdigest()
            if h in seen:
                continue
            seen.add(h)
            blocks.append(piece)
            toks.append(count_tok(piece))

    return blocks, toks


def load_texts_from_jsonl(path: str, max_chars: int = 40_000_000) -> List[str]:
    texts: List[str] = []
    total = 0
    with open(path, "r", encoding="utf-8", errors="ignore") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except Exception:
                continue
            if isinstance(obj, list):
                for m in obj:
                    if isinstance(m, dict) and isinstance(m.get("content"), str):
                        c = m["content"]
                        texts.append(c)
                        total += len(c)
            elif isinstance(obj, dict) and isinstance(obj.get("content"), str):
                c = obj["content"]
                texts.append(c)
                total += len(c)
            if total >= max_chars:
                break
    return texts


def ensure_corpus_texts(
    corpus_type: str,
    corpus_override: str,
    auto_fetch: bool = False,
) -> Tuple[List[str], List[str], bool]:
    """返回 (texts, source_files, is_zh)。"""
    if corpus_override:
        if not os.path.isfile(corpus_override) or is_lfs_pointer(corpus_override):
            raise FileNotFoundError(f"指定语料不可用（缺失或仅 LFS 指针）: {corpus_override}")
        is_zh = corpus_type == "zh_clean"
        return load_texts_from_jsonl(corpus_override), [corpus_override], is_zh

    if corpus_type == "swe_smith":
        if not os.path.isfile(DEFAULT_SWE_FILE) or is_lfs_pointer(DEFAULT_SWE_FILE):
            if auto_fetch:
                import subprocess
                os.makedirs(os.path.dirname(DEFAULT_SWE_FILE), exist_ok=True)
                rc = subprocess.call([
                    sys.executable,
                    os.path.join(HERE, "fetch_swe_smith.py"),
                    "--split", "xml",
                    "--count", "100",
                    "--max-turns", "20",
                    "--out-dir", os.path.dirname(DEFAULT_SWE_FILE),
                    "--out-file", os.path.basename(DEFAULT_SWE_FILE),
                ])
                if rc != 0:
                    raise RuntimeError("自动拉取 SWE-smith 语料失败")
            else:
                raise FileNotFoundError(
                    f"未找到 SWE-smith 语料: {DEFAULT_SWE_FILE}\n"
                    f"请先运行: python3 thvv/perf/scripts/fetch_swe_smith.py --split xml --count 100"
                )
        return load_texts_from_jsonl(DEFAULT_SWE_FILE), [DEFAULT_SWE_FILE], False

    # zh_clean: 优先读取 datasets_clean/ 下的非 LFS 文件，再查 .cache/
    candidates: List[str] = []
    for preferred in ("perf_zh_9k.jsonl", "perf_zh_16k.jsonl", "perf_zh_32k.jsonl", "perf_zh_1k.jsonl"):
        p = os.path.join(DEFAULT_CLEAN_DIR, preferred)
        if os.path.isfile(p) and not is_lfs_pointer(p):
            candidates.append(p)
    if not candidates:
        for p in sorted(glob.glob(os.path.join(CACHE_DIR, "*.jsonl"))):
            if os.path.isfile(p) and not is_lfs_pointer(p):
                candidates.append(p)
    if not candidates and os.path.isfile(DEFAULT_SWE_FILE) and not is_lfs_pointer(DEFAULT_SWE_FILE):
        # 兜底: 若中文 LFS 尚未拉取，提醒用户但仍可用英文语料或通过 setup 拉取中文集
        raise FileNotFoundError(
            "未找到可用的中文语料（datasets_clean/perf_zh_*.jsonl 当前仍为 Git LFS 指针）。\n"
            "请选择其一:\n"
            "  1) 执行: python3 thvv/perf/scripts/fetch_datasets.py --buckets \"1k 9k\"\n"
            "  2) 或显式传入: --corpus thvv/perf/datasets_swe/swe_smith_xml.jsonl"
        )
    if not candidates:
        raise FileNotFoundError("未找到可用的语料文件")

    all_texts: List[str] = []
    for p in candidates[:2]:
        all_texts.extend(load_texts_from_jsonl(p, max_chars=20_000_000))
    return all_texts, candidates[:2], True


def take_tokens(
    blocks: List[str],
    toks: List[int],
    cursor: int,
    target_tokens: int,
    header: str = "",
) -> Tuple[str, int, int, int]:
    """顺序游标拼接块直到 >= target_tokens，返回 (text, got_tokens, new_cursor, wrapped_count)。"""
    n = len(blocks)
    if n == 0:
        return header, 0, 0, 0
    parts: List[str] = [header] if header else []
    total = 0
    wrapped = 0
    idx = cursor
    guard = 0
    while total < target_tokens and guard < max(n * 4, 2000):
        pos = idx % n
        if idx > 0 and pos == 0:
            wrapped += 1
        parts.append(blocks[pos])
        total += toks[pos]
        idx += 1
        guard += 1
    return "\n\n".join(parts), total, idx, wrapped


def estimate_kv_hit(c0: int, delta: int, out_tok: int, turns: int, c0_warm: bool) -> float:
    tot_in = 0
    tot_hit = 0
    ctx = c0
    prev_out = 0
    for t in range(1, turns + 1):
        prompt = ctx + delta
        if t == 1:
            hit = c0 if c0_warm else 0
        else:
            hit = max(0, ctx - prev_out)
        tot_in += prompt
        tot_hit += hit
        prev_out = out_tok
        ctx = prompt + out_tok
    return round(tot_hit / max(tot_in, 1), 4)


def build_scenario(
    name: str,
    cfg: Dict[str, Any],
    count: int,
    out_dir: str,
    tokenizer_name: str,
    corpus_override: str,
    auto_fetch: bool,
    seed: int,
    override_init_ctx: Optional[int] = None,
    override_delta: Optional[int] = None,
    override_turns: Optional[int] = None,
    override_max_tokens: Optional[int] = None,
) -> Dict[str, Any]:
    init_ctx = override_init_ctx if override_init_ctx is not None else int(cfg["init_ctx_tokens"])
    delta = override_delta if override_delta is not None else int(cfg["delta_tokens"])
    turns = override_turns if override_turns is not None else int(cfg["max_turns"])
    max_tokens = override_max_tokens if override_max_tokens is not None else int(cfg["max_tokens"])
    prefix_groups = max(1, int(cfg.get("prefix_groups", 4)))
    sys_prompt = str(cfg["system_prompt"]).strip()
    corpus_type = str(cfg["corpus_type"])

    texts, sources, is_zh = ensure_corpus_texts(corpus_type, corpus_override, auto_fetch=auto_fetch)
    if corpus_override and corpus_type == "zh_clean":
        is_zh = False if "swe_smith" in os.path.basename(corpus_override) else is_zh

    count_tok, tok_mode = make_token_counter(tokenizer_name, is_zh=is_zh)
    blocks, toks = chunk_texts_to_blocks(texts, count_tok, block_tokens=128, is_zh=is_zh)
    if len(blocks) < 10:
        raise RuntimeError(f"可用唯一语料块过少: {len(blocks)}")

    rng = random.Random(seed + sum(ord(c) for c in name))
    order = list(range(len(blocks)))
    rng.shuffle(order)
    blocks = [blocks[i] for i in order]
    toks = [toks[i] for i in order]

    # 可选敏感词兜底脱敏
    finder = None
    words_file = os.path.join(HERE, "sensitive_words.txt")
    if load_words and SpanFinder and os.path.isfile(words_file):
        finder = SpanFinder(load_words(words_file), spaced=True)

    # 先构建 prefix_groups 组共享底盘 C0（若块数充足，优先不与 delta 重叠）
    cursor = 0
    total_wraps = 0
    prefixes: List[str] = []
    prefix_toks: List[int] = []
    for g in range(prefix_groups):
        hdr = (
            f"{sys_prompt}\n\n[共享参考底盘组 #{g + 1}/{prefix_groups} — scenario={name}]"
        )
        p_txt, p_tok, cursor, wr = take_tokens(blocks, toks, cursor, max(0, init_ctx - count_tok(hdr)), header=hdr)
        total_wraps += wr
        prefixes.append(p_txt)
        prefix_toks.append(count_tok(hdr) + p_tok)

    # 若底盘已经占满块池，重置游标继续抽 delta，并记录 unique 提示
    delta_start_cursor = cursor % len(blocks)
    if cursor >= len(blocks):
        print(
            f"[warn] [{name}] 语料唯一块 ({sum(toks):,} est tokens) 不足以同时覆盖 "
            f"{prefix_groups}×C0({init_ctx:,}) 与全部增量，将循环复用并加唯一轮次标签避免整块误命中",
            flush=True,
        )

    sessions: List[List[Dict[str, str]]] = []
    actual_delta_toks: List[int] = []
    cur = delta_start_cursor
    for s_idx in range(count):
        g = s_idx % prefix_groups
        msgs: List[Dict[str, str]] = [{"role": "system", "content": prefixes[g]}]
        for t in range(1, turns + 1):
            if is_zh:
                hdr = f"[会话 #{s_idx + 1} · 第 {t} 轮 · 请基于上文与以下新增内容继续作答]"
                asst_stub = f"已收到第 {t} 轮补充信息（会话 #{s_idx + 1}），以上内容已纳入上下文。"
            else:
                hdr = f"[session={name}-{s_idx + 1} turn={t} — Incremental update; continue based on full context]"
                asst_stub = f"Acknowledged turn {t} update for session {s_idx + 1}."
            u_txt, u_tok, cur, wr = take_tokens(blocks, toks, cur, max(32, delta - count_tok(hdr)), header=hdr)
            total_wraps += wr
            msgs.append({"role": "user", "content": u_txt})
            actual_delta_toks.append(count_tok(hdr) + u_tok)
            if t < turns:
                msgs.append({"role": "assistant", "content": asst_stub})
        if finder and mask_obj:
            mask_obj(msgs, finder)
        sessions.append(msgs)

    os.makedirs(out_dir, exist_ok=True)
    out_path = os.path.join(out_dir, f"{name}.jsonl")
    meta_path = os.path.join(out_dir, f"META_{name}.json")
    with open(out_path, "w", encoding="utf-8") as fh:
        for msgs in sessions:
            fh.write(json.dumps(msgs, ensure_ascii=False) + "\n")

    est_warm = estimate_kv_hit(init_ctx, delta, max_tokens, turns, c0_warm=True)
    est_cold = estimate_kv_hit(init_ctx, delta, max_tokens, turns, c0_warm=False)
    avg_d = round(sum(actual_delta_toks) / max(len(actual_delta_toks), 1), 1)

    meta = {
        "scenario": name,
        "label": cfg.get("label", name),
        "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "output_file": f"{name}.jsonl",
        "file_size_mb": round(os.path.getsize(out_path) / (1024 * 1024), 2),
        "tokenizer_mode": tok_mode,
        "corpus_sources": sources,
        "unique_blocks": len(blocks),
        "unique_pool_est_tokens": sum(toks),
        "pool_wraps": total_wraps,
        "sessions": count,
        "prefix_groups": prefix_groups,
        "turns_per_session": turns,
        "init_ctx_tokens_target": init_ctx,
        "init_ctx_tokens_actual_mean": round(sum(prefix_toks) / len(prefix_toks), 1),
        "delta_tokens_target": delta,
        "delta_tokens_actual_mean": avg_d,
        "max_tokens": max_tokens,
        "target_kv_hit": float(cfg.get("target_kv_hit", 0.90)),
        "estimated_kv_hit_warm_c0": est_warm,
        "estimated_kv_hit_cold_c0": est_cold,
        "note": "含 4 组 128-token 对齐共享底盘 C0，配合 warmup_num=8 (4×2) 预热后可稳定超过 90% KV 缓存利用率；会话轮间消息在 evalscope --multi-turn 下由模型真实输出动态替换。",
    }
    with open(meta_path, "w", encoding="utf-8") as fh:
        json.dump(meta, fh, ensure_ascii=False, indent=2)

    print(
        f"[done] [{name}] -> {out_path} ({meta['file_size_mb']} MB, {count} sessions × {turns} turns)\n"
        f"       C0≈{meta['init_ctx_tokens_actual_mean']:.0f} tok ({prefix_groups}组) | "
        f"Δ≈{avg_d:.0f} tok | max_tokens={max_tokens} | "
        f"预计 KV 命中: 预热={est_warm * 100:.2f}% / 冷启={est_cold * 100:.2f}%"
    )
    return meta


def main() -> int:
    with open(SCENARIOS_PATH, "r", encoding="utf-8") as f:
        all_cfg = json.load(f)
    scenarios = all_cfg["scenarios"]

    ap = argparse.ArgumentParser(description="构建 chat / code / agent 高缓存命中多轮压测数据集")
    ap.add_argument("--scenario", default="all", choices=["chat", "code", "agent", "all"])
    ap.add_argument("--count", type=int, default=0, help="会话数（0=使用 scenarios.json 默认值）")
    ap.add_argument("--init-ctx", type=int, default=None, help="覆盖初始共享底盘 C0 token 数")
    ap.add_argument("--delta-tokens", type=int, default=None, help="覆盖每轮新增 token 数")
    ap.add_argument("--max-turns", type=int, default=None, help="覆盖每会话轮数")
    ap.add_argument("--max-tokens", type=int, default=None, help="覆盖单轮输出上限")
    ap.add_argument("--tokenizer", default="", help="可选 HF tokenizer 仓库名（缺省自动粗估）")
    ap.add_argument("--corpus", default="", help="手动指定 JSONL 语料路径")
    ap.add_argument("--auto-fetch", action="store_true", help="缺失 SWE-smith 语料时自动拉取")
    ap.add_argument("--out-dir", default=DEFAULT_OUT_DIR)
    ap.add_argument("--seed", type=int, default=20261221)
    args = ap.parse_args()

    targets = list(scenarios.keys()) if args.scenario == "all" else [args.scenario]
    for name in targets:
        cfg = scenarios[name]
        n = args.count if args.count > 0 else int(cfg["default_number"])
        build_scenario(
            name=name,
            cfg=cfg,
            count=n,
            out_dir=os.path.abspath(args.out_dir),
            tokenizer_name=args.tokenizer,
            corpus_override=args.corpus,
            auto_fetch=args.auto_fetch,
            seed=args.seed,
            override_init_ctx=args.init_ctx,
            override_delta=args.delta_tokens,
            override_turns=args.max_turns,
            override_max_tokens=args.max_tokens,
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
