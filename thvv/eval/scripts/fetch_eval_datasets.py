#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""预下载并缓存模型质量评测（eval）数据集到 thvv/eval/datasets/repos/。

说明：
- 下载完成后在对应目录写入 `.mirror_complete` 标记，thvv/eval/scripts/run_eval.py 会自动
  注入 `local_path`，评测时直接读取本地缓存，无需重复联网拉取。
- 自动适配海外与国内网络：
  * 海外机器（HuggingFace 可达）优先走 HuggingFace Hub，遇到 gated/404 自动回退 ModelScope；
  * 国内无代理机器优先走 ModelScope，失败回退 HuggingFace Hub。
  * 可通过环境变量 `EVAL_DATASET_HUB=hf|modelscope|auto` 或 `REGION=overseas|cn` 指定。
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Dict, List, Optional, Tuple

SCRIPT_DIR = Path(__file__).resolve().parent
EVAL_DIR = SCRIPT_DIR.parent
THVV_DIR = EVAL_DIR.parent
DEFAULT_DATASET_DIR = EVAL_DIR / "datasets"

_PERF_SCRIPTS = THVV_DIR / "perf" / "scripts"
if _PERF_SCRIPTS.is_dir() and str(_PERF_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_PERF_SCRIPTS))

try:
    from net_region import choose_hub_order as _shared_choose_hub_order  # type: ignore
except Exception:
    _shared_choose_hub_order = None  # type: ignore

# 与 run_eval.py 的 repo_map 严格保持一致
# 字段: key -> (local_repo_dir, hf_repo_id, ms_repo_id, description)
# 默认下载的 6 个核心质量评测数据集（setup --all / --with-eval 默认拉取）：
#   ArXiv-Math / AIME-2025 / MMLU-Pro / GPQA-Diamond / Humanity's-Last-Exam (HLE) / LongBench-v2
EVAL_DATASET_REPOS: Dict[str, Tuple[str, Optional[str], Optional[str], str]] = {
    "arxivmath": ("evalscope--arxivmath", "evalscope/arxivmath", "evalscope/arxivmath", "ArXiv-Math 数学评测"),
    "aime25": ("evalscope--aime25", "evalscope/aime25", "evalscope/aime25", "AIME-2025 数学竞赛"),
    "mmlu_pro": ("TIGER-Lab--MMLU-Pro", "TIGER-Lab/MMLU-Pro", "TIGER-Lab/MMLU-Pro", "MMLU-Pro 多学科多选"),
    "gpqa_diamond": ("AI-ModelScope--gpqa_diamond", None, "AI-ModelScope/gpqa_diamond", "GPQA-Diamond 研究生问答"),
    "hle": ("cais--hle", "cais/hle", "cais/hle", "Humanity's-Last-Exam (HLE) 综合评测"),
    "longbench_v2": ("ZhipuAI--LongBench-v2", "THUDM/LongBench-v2", "ZhipuAI/LongBench-v2", "LongBench-v2 长上下文"),
}

# 其余可选质量评测数据集（通过 --datasets <name> 显式指定时下载）
OPTIONAL_EVAL_REPOS: Dict[str, Tuple[str, Optional[str], Optional[str], str]] = {
    "tau2_bench": ("evalscope--tau2-bench-data", "evalscope/tau2-bench-data", "evalscope/tau2-bench-data", "tau2-bench Agent 对话"),
    "simple_qa": ("evalscope--SimpleQA", "evalscope/SimpleQA", "evalscope/SimpleQA", "SimpleQA 事实准确性"),
    "swe_bench_verified_mini_agentic": (
        "evalscope--swe-bench-verified-mini",
        None,
        "evalscope/swe-bench-verified-mini",
        "SWE-Bench Verified Mini",
    ),
    "swe_bench_pro": ("ScaleAI--SWE-bench_Pro", "ScaleAI/SWE-bench_Pro", "ScaleAI/SWE-bench_Pro", "SWE-Bench Pro"),
    "math_vision": ("evalscope--MathVision", "MathLLMs/MathVision", "evalscope/MathVision", "MathVision 数学视觉推理"),
    "hallusion_bench": ("lmms-lab--HallusionBench", "lmms-lab/HallusionBench", "lmms-lab/HallusionBench", "HallusionBench 图像幻觉检测"),
    "live_code_bench": (
        "evalscope--livecodebench_code_generation_lite_parquet",
        "evalscope/livecodebench_code_generation_lite_parquet",
        "evalscope/livecodebench_code_generation_lite_parquet",
        "LiveCodeBench 代码生成（>42 GB，按需显式指定）",
    ),
}

ALL_KNOWN_REPOS: Dict[str, Tuple[str, Optional[str], Optional[str], str]] = {
    **EVAL_DATASET_REPOS,
    **OPTIONAL_EVAL_REPOS,
}

DEFAULT_DATASETS = list(EVAL_DATASET_REPOS.keys())


def _hf_reachable() -> bool:
    url = os.environ.get("HF_ENDPOINT", "https://huggingface.co").rstrip("/")
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "yuanji-sla-benchmark/fetch_eval_datasets"},
        method="HEAD",
    )
    try:
        with urllib.request.urlopen(req, timeout=3.5):
            return True
    except urllib.error.HTTPError:
        return True
    except Exception:
        return False


def _choose_hub_order() -> Tuple[str, str]:
    if _shared_choose_hub_order is not None:
        return _shared_choose_hub_order("EVAL_DATASET_HUB")
    hub = os.environ.get("EVAL_DATASET_HUB", "auto").strip().lower()
    region = os.environ.get("REGION", "").strip().lower()
    if hub in ("hf", "huggingface"):
        return ("hf", "modelscope")
    if hub in ("ms", "modelscope"):
        return ("modelscope", "hf")
    if region == "cn":
        return ("modelscope", "hf")
    if region == "overseas":
        return ("hf", "modelscope")
    return ("hf", "modelscope") if _hf_reachable() else ("modelscope", "hf")


def _dir_size_bytes(path: Path) -> int:
    total = 0
    for p in path.rglob("*"):
        if p.is_file():
            try:
                total += p.stat().st_size
            except OSError:
                pass
    return total


def _fmt_size(path: Path) -> str:
    b = _dir_size_bytes(path)
    if b >= 1024 * 1024:
        return f"{b / 1024 / 1024:.1f} MB"
    if b >= 1024:
        return f"{b / 1024:.1f} KB"
    return f"{b} B"


def _is_cached(repo_path: Path) -> bool:
    return (repo_path / ".mirror_complete").is_file()


def _download_hf(repo_id: str, local_dir: Path) -> None:
    from huggingface_hub import snapshot_download

    local_dir.mkdir(parents=True, exist_ok=True)
    snapshot_download(
        repo_id=repo_id,
        repo_type="dataset",
        local_dir=str(local_dir),
    )


def _download_ms(repo_id: str, local_dir: Path) -> None:
    from modelscope.hub.snapshot_download import dataset_snapshot_download

    local_dir.mkdir(parents=True, exist_ok=True)
    dataset_snapshot_download(
        dataset_id=repo_id,
        local_dir=str(local_dir),
    )


def _parse_datasets(raw: Optional[List[str]]) -> List[str]:
    if not raw:
        return list(DEFAULT_DATASETS)
    out: List[str] = []
    for item in raw:
        for tok in re.split(r"[\s,]+", item.strip()):
            if not tok:
                continue
            if tok == "all":
                return list(DEFAULT_DATASETS)
            if tok not in out:
                out.append(tok)
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="预下载模型质量评测（eval）数据集缓存")
    ap.add_argument(
        "--dataset-dir",
        default=os.environ.get("EVAL_DATASET_DIR", str(DEFAULT_DATASET_DIR)),
        help="质量评测数据集根目录（默认 thvv/eval/datasets）",
    )
    ap.add_argument(
        "--datasets",
        nargs="*",
        default=None,
        help=f"要预下载的数据集（默认 6 个核心集: {' '.join(DEFAULT_DATASETS)}）",
    )
    ap.add_argument("--check-only", action="store_true", help="仅检查本地缓存状态，不下载")
    ap.add_argument("--force", action="store_true", help="强制重新下载")
    args = ap.parse_args()

    repos_root = Path(args.dataset_dir) / "repos"
    targets = _parse_datasets(args.datasets)

    if args.check_only:
        missing = 0
        for key in targets:
            if key not in ALL_KNOWN_REPOS:
                print(f"  ? {key}（未在预下载镜像表内，运行时由 evalscope 自动拉取）")
                continue
            dir_name, _, _, desc = ALL_KNOWN_REPOS[key]
            repo_path = repos_root / dir_name
            if _is_cached(repo_path):
                print(f"  ✓ {key:<32} 已缓存 ({_fmt_size(repo_path)}) — {desc}")
            else:
                print(f"  ✗ {key:<32} 未预下载（运行 setup --all 自动下载）— {desc}")
                missing += 1
        return 0 if missing == 0 else 1

    hub_order = _choose_hub_order()
    print(f"[eval-datasets] 缓存目录: {repos_root} (源顺序: {' -> '.join(hub_order)})", flush=True)

    ok_cnt = 0
    warn_cnt = 0
    for key in targets:
        if key not in ALL_KNOWN_REPOS:
            print(f"  [skip] {key} 不在本地镜像映射表内，跳过预下载", flush=True)
            continue
        dir_name, hf_id, ms_id, desc = ALL_KNOWN_REPOS[key]
        repo_path = repos_root / dir_name
        if not args.force and _is_cached(repo_path):
            print(f"  ✓ {key:<32} 已缓存 ({_fmt_size(repo_path)})", flush=True)
            ok_cnt += 1
            continue

        downloaded_via = None
        downloaded_repo = None
        errors: List[str] = []

        for hub in hub_order:
            repo_id = hf_id if hub == "hf" else ms_id
            if not repo_id:
                continue
            print(f"  ↓ {key:<32} 正在从 {hub} ({repo_id}) 下载...", flush=True)
            try:
                if hub == "hf":
                    _download_hf(repo_id, repo_path)
                else:
                    _download_ms(repo_id, repo_path)
                downloaded_via = hub
                downloaded_repo = repo_id
                break
            except Exception as exc:
                err_msg = str(exc).splitlines()[0][:180]
                errors.append(f"{hub}({repo_id}): {err_msg}")
                print(f"    [warn] {hub} 下载失败，尝试回退: {err_msg}", file=sys.stderr, flush=True)

        if downloaded_via:
            marker = {
                "dataset": key,
                "source": downloaded_via,
                "repo_id": downloaded_repo,
                "downloaded_at_utc": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            }
            (repo_path / ".mirror_complete").write_text(
                json.dumps(marker, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
            print(f"  ✓ {key:<32} 下载完成 via {downloaded_via} ({_fmt_size(repo_path)})", flush=True)
            ok_cnt += 1
        else:
            print(
                f"  ⚠ {key:<32} 预下载未完成（如为受限数据集可配置 HF_TOKEN 后重试，运行时 evalscope 也会按需拉取）",
                file=sys.stderr,
                flush=True,
            )
            for e in errors:
                print(f"      - {e}", file=sys.stderr)
            warn_cnt += 1

    print(f"[eval-datasets] 完成：成功/已缓存 {ok_cnt}/{len(targets)} 个，跳过/需令牌 {warn_cnt} 个。", flush=True)
    return 0 if ok_cnt > 0 or warn_cnt == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
