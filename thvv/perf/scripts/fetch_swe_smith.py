#!/usr/bin/env python3
"""从 Hugging Face 拉取 SWE-bench/SWE-smith-trajectories 样本并转为
yuanji-sla-benchmark / evalscope perf (custom_multi_turn) 可直接使用的 JSONL。

特点:
  - 无需 Docker、无需安装 datasets/pyarrow，直接通过 HF Datasets Server JSON API
    按分散 offset 分页采样，不下载数 GB 全量 Parquet 文件。
  - 按 repo (instance_id 前缀) 分散限流 (--per-repo-max)，避免同仓库扎堆导致
    KV Cache 命中率虚高。
  - 默认使用 xml 分片 (纯 system/user/assistant)；选择 tool 分片时自动将
    role=tool 合并为 user、tool_calls 序列化为文本。
  - 输出每行一个 JSON 数组: [{"role": "...", "content": "..."}, ...]。
  - 复用 sanitize_dataset.py 敏感词表扫描/脱敏，并生成含轮次与本轮增量分布的 META JSON。

用法示例:
  python3 thvv/perf/scripts/fetch_swe_smith.py --split xml --count 50 --max-turns 20
  python3 thvv/perf/scripts/fetch_swe_smith.py --split ticks --count 200 --only-resolved --per-repo-max 2
"""

from __future__ import annotations

import argparse
import json
import math
import os
import random
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from typing import Any, Dict, List, Optional, Tuple

HERE = os.path.dirname(os.path.abspath(__file__))
PERF_DIR = os.path.dirname(HERE)
DEFAULT_OUT_DIR = os.path.join(PERF_DIR, "datasets_swe")
DEFAULT_WORDS = os.path.join(HERE, "sensitive_words.txt")
HF_DATASET = "SWE-bench/SWE-smith-trajectories"
MS_DATASET_BASE = "https://modelscope.cn/datasets/SWE-bench/SWE-smith-trajectories/resolve/master"
MS_SPLIT_SHARD = {
    "xml": "data/xml-00000-of-00008.parquet",
    "ticks": "data/ticks-00000-of-00008.parquet",
    "tool": "data/tool-00000-of-00008.parquet",
}
_HF_DS_SERVER = os.environ.get("HF_DATASETS_SERVER", "https://datasets-server.huggingface.co").rstrip("/")
HF_SPLITS_URL = f"{_HF_DS_SERVER}/splits"
HF_ROWS_URL = f"{_HF_DS_SERVER}/rows"

sys.path.insert(0, HERE)
try:
    from sanitize_dataset import SpanFinder, load_words, mask_obj  # type: ignore
except Exception:
    SpanFinder = None
    load_words = None
    mask_obj = None

try:
    from net_region import choose_hub_order  # type: ignore
except Exception:
    choose_hub_order = None  # type: ignore


def http_get_json(url: str, timeout: int = 30, retries: int = 4) -> Dict[str, Any]:
    last_err: Optional[Exception] = None
    for attempt in range(retries):
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "yuanji-sla-benchmark/fetch_swe_smith"},
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            last_err = e
            if e.code in (429, 500, 502, 503, 504):
                wait = min(2 ** attempt * 1.5, 15.0)
                time.sleep(wait)
                continue
            raise
        except Exception as e:
            last_err = e
            time.sleep(min(2 ** attempt, 10.0))
    raise RuntimeError(f"请求失败 ({url}): {last_err}")


def fetch_rows_page(split: str, offset: int, length: int) -> Tuple[List[Dict[str, Any]], int]:
    qs = urllib.parse.urlencode({
        "dataset": HF_DATASET,
        "config": "default",
        "split": split,
        "offset": offset,
        "length": length,
    })
    data = http_get_json(f"{HF_ROWS_URL}?{qs}")
    total = int(data.get("num_rows_total") or 0)
    rows = [item.get("row", {}) for item in data.get("rows", [])]
    return rows, total


def _choose_swe_sources(cli_source: str) -> Tuple[str, ...]:
    src = (cli_source or os.environ.get("SWE_SOURCE", "auto")).strip().lower()
    if src in ("ms", "modelscope"):
        return ("modelscope", "hf")
    if src in ("hf", "huggingface"):
        return ("hf", "modelscope")
    if choose_hub_order is not None:
        return choose_hub_order("SWE_SOURCE")
    region = os.environ.get("REGION", "").strip().lower()
    return ("modelscope", "hf") if region == "cn" else ("hf", "modelscope")


def _download_ms_parquet_shard(split: str, cache_dir: str) -> str:
    """从 ModelScope 下载单个 parquet 分片（~105 MB，含 ~3200 条轨迹）并缓存复用。"""
    rel = MS_SPLIT_SHARD[split]
    os.makedirs(cache_dir, exist_ok=True)
    local_pq = os.path.join(cache_dir, os.path.basename(rel))
    if os.path.isfile(local_pq) and os.path.getsize(local_pq) > 10 * 1024 * 1024:
        print(f"[modelscope] 命中本地分片缓存: {local_pq}", flush=True)
        return local_pq

    url = f"{MS_DATASET_BASE}/{rel}"
    tmp_pq = local_pq + ".tmp"
    print(f"[modelscope] 正在从 ModelScope 下载单分片 ({rel}) <- {url}", flush=True)
    req = urllib.request.Request(url, headers={"User-Agent": "yuanji-sla-benchmark/fetch_swe_smith"})
    t0 = time.monotonic()
    downloaded = 0
    last_pct = -1
    try:
        with urllib.request.urlopen(req, timeout=180) as resp, open(tmp_pq, "wb") as out:
            cl = resp.headers.get("Content-Length")
            total = int(cl) if cl and cl.isdigit() else 0
            while True:
                chunk = resp.read(1024 * 1024)
                if not chunk:
                    break
                out.write(chunk)
                downloaded += len(chunk)
                if total > 0:
                    pct = int(downloaded * 100 / total)
                    if pct >= last_pct + 25 or pct == 100:
                        speed = (downloaded / 1024 / 1024) / max(time.monotonic() - t0, 1e-3)
                        print(
                            f"    ... {os.path.basename(rel)}: {downloaded / 1024 / 1024:.1f} / "
                            f"{total / 1024 / 1024:.1f} MB ({pct}%, {speed:.1f} MB/s)",
                            flush=True,
                        )
                        last_pct = pct
        os.replace(tmp_pq, local_pq)
        return local_pq
    except Exception:
        if os.path.exists(tmp_pq):
            os.remove(tmp_pq)
        raise


def _sample_from_modelscope(
    args: argparse.Namespace,
    out_dir: str,
    finder: Any,
) -> Tuple[List[Tuple[str, bool, str, List[Dict[str, str]]]], int, int]:
    cache_dir = os.path.join(out_dir, ".cache")
    pq_path = _download_ms_parquet_shard(args.split, cache_dir)

    rows_list: List[Dict[str, Any]] = []
    try:
        import pyarrow.parquet as pq  # type: ignore

        table = pq.read_table(
            pq_path,
            columns=["traj_id", "instance_id", "resolved", "model", "messages"],
        )
        rows_list = table.to_pylist()
    except Exception:
        import pandas as pd  # type: ignore

        df = pd.read_parquet(pq_path, columns=["traj_id", "instance_id", "resolved", "model", "messages"])
        rows_list = df.to_dict(orient="records")

    rng = random.Random(args.seed)
    indices = list(range(len(rows_list)))
    rng.shuffle(indices)

    repo_counts: Counter = Counter()
    seen_traj: set = set()
    kept: List[Tuple[str, bool, str, List[Dict[str, str]]]] = []
    scanned = 0
    sanitized_hits = 0

    for idx in indices:
        if len(kept) >= args.count:
            break
        row = rows_list[idx]
        scanned += 1
        traj_id = str(row.get("traj_id") or "")
        if traj_id and traj_id in seen_traj:
            continue
        resolved = bool(row.get("resolved"))
        if args.only_resolved and not resolved:
            continue
        inst_id = str(row.get("instance_id") or "")
        repo = extract_repo(inst_id)
        if args.per_repo_max > 0 and repo_counts[repo] >= args.per_repo_max:
            continue
        try:
            msgs = normalize_messages(row.get("messages"), max_user_turns=args.max_turns)
        except Exception:
            continue
        if sum(1 for m in msgs if m["role"] == "user") < args.min_turns:
            continue
        if finder and mask_obj and mask_obj(msgs, finder) > 0:
            sanitized_hits += 1
        if traj_id:
            seen_traj.add(traj_id)
        repo_counts[repo] += 1
        kept.append((repo, resolved, str(row.get("model") or ""), msgs))

    print(
        f"[modelscope] 分片共 {len(rows_list)} 行，扫描 {scanned} 行，采样 {len(kept)}/{args.count} 条 "
        f"(repos={len(repo_counts)})",
        flush=True,
    )
    return kept, scanned, sanitized_hits


def _sample_from_hf(
    args: argparse.Namespace,
    finder: Any,
) -> Tuple[List[Tuple[str, bool, str, List[Dict[str, str]]]], int, int]:
    _, total_rows = fetch_rows_page(args.split, offset=0, length=1)
    if total_rows <= 0:
        raise RuntimeError(f"无法获取 {HF_DATASET} ({args.split}) 总行数")
    print(f"[hf] {HF_DATASET} split={args.split} total_rows={total_rows}", flush=True)

    rng = random.Random(args.seed)
    page_size = max(1, min(args.page_size, 100))
    max_offset = max(0, total_rows - page_size)
    bucket_count = max(args.max_pages, 1)
    step = max(1, max_offset // bucket_count) if max_offset > 0 else 1
    offsets = []
    for i in range(bucket_count):
        base = min(i * step, max_offset)
        jitter = rng.randint(0, max(0, min(step - 1, max_offset - base))) if step > 1 else 0
        offsets.append(base + jitter)
    rng.shuffle(offsets)

    repo_counts: Counter = Counter()
    seen_traj: set = set()
    kept: List[Tuple[str, bool, str, List[Dict[str, str]]]] = []
    scanned = 0
    sanitized_hits = 0

    for p_idx, offset in enumerate(offsets, 1):
        if len(kept) >= args.count:
            break
        try:
            rows, _ = fetch_rows_page(args.split, offset=offset, length=page_size)
        except Exception as e:
            print(f"[warn] 分页 {p_idx}/{len(offsets)} offset={offset} 失败，跳过: {e}", flush=True)
            continue

        for row in rows:
            scanned += 1
            if len(kept) >= args.count:
                break
            traj_id = str(row.get("traj_id") or "")
            if traj_id and traj_id in seen_traj:
                continue
            resolved = bool(row.get("resolved"))
            if args.only_resolved and not resolved:
                continue
            inst_id = str(row.get("instance_id") or "")
            repo = extract_repo(inst_id)
            if args.per_repo_max > 0 and repo_counts[repo] >= args.per_repo_max:
                continue
            try:
                msgs = normalize_messages(row.get("messages"), max_user_turns=args.max_turns)
            except Exception:
                continue
            if sum(1 for m in msgs if m["role"] == "user") < args.min_turns:
                continue
            if finder and mask_obj and mask_obj(msgs, finder) > 0:
                sanitized_hits += 1
            if traj_id:
                seen_traj.add(traj_id)
            repo_counts[repo] += 1
            kept.append((repo, resolved, str(row.get("model") or ""), msgs))

        print(
            f"[fetch] page {p_idx}/{len(offsets)} offset={offset} scanned={scanned} "
            f"kept={len(kept)}/{args.count} repos={len(repo_counts)}",
            flush=True,
        )
    return kept, scanned, sanitized_hits


def extract_repo(instance_id: str) -> str:
    if not instance_id:
        return "unknown"
    # 例: django__channels.a144b4b8.lm_rewrite__9vzepjtr -> django__channels
    return instance_id.split(".", 1)[0].strip() or "unknown"


def _content_to_text(content: Any) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for p in content:
            if isinstance(p, dict):
                txt = p.get("text")
                if isinstance(txt, str):
                    parts.append(txt)
            elif isinstance(p, str):
                parts.append(p)
        return "\n".join(parts)
    return str(content)


def normalize_messages(raw_messages: Any, max_user_turns: int) -> List[Dict[str, str]]:
    if isinstance(raw_messages, str):
        msgs = json.loads(raw_messages)
    elif isinstance(raw_messages, list):
        msgs = raw_messages
    else:
        return []

    cleaned: List[Dict[str, str]] = []
    for m in msgs:
        if not isinstance(m, dict):
            continue
        role = str(m.get("role", "")).strip().lower()
        text = _content_to_text(m.get("content")).strip()

        # tool split 兼容: tool_calls 序列化为文本, role=tool 并入 user
        if role == "assistant":
            tool_calls = m.get("tool_calls")
            if tool_calls:
                tc_txt = json.dumps(tool_calls, ensure_ascii=False)
                text = f"{text}\n\n[tool_calls]\n{tc_txt}".strip()
        elif role == "tool":
            role = "user"
            if text:
                text = f"[tool_output]\n{text}"
        elif role not in ("system", "user"):
            continue

        if not text:
            continue

        # system 仅保留首条，避免多轮中间插 system 触发接口报错
        if role == "system":
            if not cleaned:
                cleaned.append({"role": "system", "content": text})
            continue

        # 合并相邻同角色消息，确保严格 user/assistant 交替
        if cleaned and cleaned[-1]["role"] == role:
            cleaned[-1]["content"] += "\n\n" + text
        else:
            cleaned.append({"role": role, "content": text})

    # 保证首条非 system 消息为 user
    start = 1 if cleaned and cleaned[0]["role"] == "system" else 0
    while start < len(cleaned) and cleaned[start]["role"] != "user":
        cleaned.pop(start)

    # 按 max_user_turns 截断（保留对应完整 assistant 或截到第 K 个 user turn 后一轮）
    out: List[Dict[str, str]] = []
    user_turns = 0
    for msg in cleaned:
        if msg["role"] == "user":
            if user_turns >= max_user_turns:
                break
            user_turns += 1
        out.append(msg)

    return out


def percentile(vals: List[float], p: float) -> float:
    if not vals:
        return 0.0
    s = sorted(vals)
    idx = (len(s) - 1) * (p / 100.0)
    lo = int(math.floor(idx))
    hi = int(math.ceil(idx))
    if lo == hi:
        return round(float(s[lo]), 1)
    return round(float(s[lo] + (s[hi] - s[lo]) * (idx - lo)), 1)


def approx_tokens(text: str) -> int:
    # 粗估: 英文代码/终端文本约 3.6 字符/token，仅作分布参考
    return max(1, int(round(len(text) / 3.6)))


def collect_stats(samples: List[Tuple[str, bool, str, List[Dict[str, str]]]]) -> Dict[str, Any]:
    repo_counter: Counter = Counter()
    model_counter: Counter = Counter()
    resolved_cnt = 0
    msg_lens: List[float] = []
    user_turns_list: List[float] = []
    first_user_toks: List[float] = []
    total_toks_list: List[float] = []
    delta_toks_list: List[float] = []

    for repo, resolved, model, msgs in samples:
        repo_counter[repo] += 1
        model_counter[model or "unknown"] += 1
        if resolved:
            resolved_cnt += 1
        msg_lens.append(len(msgs))
        u_msgs = [m for m in msgs if m["role"] == "user"]
        user_turns_list.append(len(u_msgs))
        if u_msgs:
            sys_len = approx_tokens(msgs[0]["content"]) if msgs and msgs[0]["role"] == "system" else 0
            first_user_toks.append(sys_len + approx_tokens(u_msgs[0]["content"]))
            for um in u_msgs[1:]:
                delta_toks_list.append(approx_tokens(um["content"]))
        total_toks_list.append(sum(approx_tokens(m["content"]) for m in msgs))

    def dist(arr: List[float]) -> Dict[str, float]:
        if not arr:
            return {"min": 0, "p50": 0, "p90": 0, "max": 0, "mean": 0}
        return {
            "min": round(min(arr), 1),
            "p50": percentile(arr, 50),
            "p90": percentile(arr, 90),
            "max": round(max(arr), 1),
            "mean": round(sum(arr) / len(arr), 1),
        }

    return {
        "count": len(samples),
        "unique_repos": len(repo_counter),
        "resolved_count": resolved_cnt,
        "models": dict(model_counter.most_common(10)),
        "top_repos": dict(repo_counter.most_common(15)),
        "messages_per_session": dist(msg_lens),
        "user_turns_per_session": dist(user_turns_list),
        "approx_first_turn_tokens": dist(first_user_toks),
        "approx_delta_user_tokens_after_turn1": dist(delta_toks_list),
        "approx_total_session_tokens": dist(total_toks_list),
        "token_note": "约按 3.6 chars/token 粗估，正式压测以目标模型 tokenizer 为准",
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="拉取并清洗 SWE-smith-trajectories 多轮压测样本")
    ap.add_argument("--split", default="xml", choices=["xml", "ticks", "tool"],
                    help="HF 数据分片（推荐 xml 或 ticks，纯 text 对话角色）")
    ap.add_argument("--count", type=int, default=50, help="目标采样会话条数")
    ap.add_argument("--min-turns", type=int, default=3, help="最少 user 轮数")
    ap.add_argument("--max-turns", type=int, default=20, help="每条会话截断保留的最大 user 轮数")
    ap.add_argument("--per-repo-max", type=int, default=2, help="同一 repo 最多保留多少条，防止前缀重复虚高命中率")
    ap.add_argument("--only-resolved", action="store_true", help="仅保留 resolved=True 的轨迹")
    ap.add_argument("--max-pages", type=int, default=40, help="最多扫描多少个 API 分页（每页最多 100 行）")
    ap.add_argument("--page-size", type=int, default=20, help="每页拉取行数（建议 10~30，控制内存与响应时间）")
    ap.add_argument("--seed", type=int, default=20261221, help="随机打散偏移的种子")
    ap.add_argument("--no-sanitize", action="store_true", help="跳过敏感词扫描/脱敏")
    ap.add_argument(
        "--source",
        default=os.environ.get("SWE_SOURCE", "auto"),
        choices=["auto", "modelscope", "hf"],
        help="数据源：auto（国内自动走 ModelScope，海外走 HF）/ modelscope / hf",
    )
    ap.add_argument("--out-dir", default=DEFAULT_OUT_DIR, help="输出目录")
    ap.add_argument("--out-file", default="", help="输出 JSONL 文件名（默认 swe_smith_<split>.jsonl）")
    args = ap.parse_args()

    out_dir = os.path.abspath(args.out_dir)
    os.makedirs(out_dir, exist_ok=True)
    out_name = args.out_file or f"swe_smith_{args.split}.jsonl"
    out_path = os.path.join(out_dir, out_name)
    meta_path = os.path.join(out_dir, f"META_{args.split}.json")

    finder = None
    if not args.no_sanitize and load_words and SpanFinder and os.path.isfile(DEFAULT_WORDS):
        words = load_words(DEFAULT_WORDS)
        finder = SpanFinder(words, spaced=True)
        print(f"[sanitize] 已加载敏感词表: {len(words)} 条", flush=True)

    sources = _choose_swe_sources(args.source)
    print(f"[swe] 数据源顺序: {' -> '.join(sources)}", flush=True)

    kept: List[Tuple[str, bool, str, List[Dict[str, str]]]] = []
    scanned = 0
    sanitized_hits = 0
    used_source = ""
    errors: List[str] = []

    for src in sources:
        try:
            if src == "modelscope":
                kept, scanned, sanitized_hits = _sample_from_modelscope(args, out_dir, finder)
            else:
                kept, scanned, sanitized_hits = _sample_from_hf(args, finder)
            if kept:
                used_source = src
                break
        except Exception as exc:
            errors.append(f"{src}: {exc}")
            print(f"[warn] via {src} 拉取失败，尝试回退: {exc}", file=sys.stderr, flush=True)

    if not kept:
        raise RuntimeError(f"未采集到任何符合条件的轨迹样本（{'; '.join(errors)}）")

    page_size = max(1, min(args.page_size, 100))

    with open(out_path, "w", encoding="utf-8") as fh:
        for _, _, _, msgs in kept:
            fh.write(json.dumps(msgs, ensure_ascii=False) + "\n")

    stats = collect_stats(kept)
    meta = {
        "source": f"{used_source}:{HF_DATASET}",
        "split": args.split,
        "output_file": out_name,
        "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "params": {
            "count": args.count,
            "min_turns": args.min_turns,
            "max_turns": args.max_turns,
            "per_repo_max": args.per_repo_max,
            "only_resolved": args.only_resolved,
            "seed": args.seed,
            "page_size": page_size,
            "max_pages": args.max_pages,
        },
        "scanned_rows": scanned,
        "sanitized_hit_sessions": sanitized_hits,
        "file_size_mb": round(os.path.getsize(out_path) / (1024 * 1024), 2),
        "stats": stats,
    }
    with open(meta_path, "w", encoding="utf-8") as fh:
        json.dump(meta, fh, ensure_ascii=False, indent=2)

    print(f"\n[done] 写出: {out_path} ({meta['file_size_mb']} MB, {len(kept)} 条会话, {stats['unique_repos']} 个仓库)")
    print(f"[done] 统计: {meta_path}")
    print(f"       user 轮数: P50={stats['user_turns_per_session']['p50']} P90={stats['user_turns_per_session']['p90']} Max={stats['user_turns_per_session']['max']}")
    print(f"       首轮粗估 tokens: P50={stats['approx_first_turn_tokens']['p50']} P90={stats['approx_first_turn_tokens']['p90']}")
    print(f"       后续单轮增量粗估 tokens: P50={stats['approx_delta_user_tokens_after_turn1']['p50']} P90={stats['approx_delta_user_tokens_after_turn1']['p90']} Max={stats['approx_delta_user_tokens_after_turn1']['max']}")
    print(f"       整场累计粗估 tokens: P50={stats['approx_total_session_tokens']['p50']} P90={stats['approx_total_session_tokens']['p90']} Max={stats['approx_total_session_tokens']['max']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
