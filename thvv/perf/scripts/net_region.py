#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""网络区域自动探测与国内/海外镜像源决策模块（纯标准库，安装第三方依赖前即可运行）。

核心原则：
1. 显式环境变量优先级最高：
   - REGION=cn|overseas
   - PIP_INDEX_URL / UV_DEFAULT_INDEX
   - TOKENIZER_SOURCE=modelscope|hf|auto
   - EVAL_DATASET_HUB=modelscope|hf|auto
   - SWE_SOURCE=modelscope|hf|auto
2. 自动探测（REGION 未显式指定时）：
   - 同时测量 modelscope.cn 与 huggingface.co（或 HF_ENDPOINT）的连通性与延迟；
   - 只要 HF 不可达、或 ModelScope 延迟明显更优（ms_ms <= hf_ms * 1.2），即判定为国内环境 (cn)，
     避免“国内机器有弱代理/偶发可通 HF 的 HEAD 请求，结果大文件却被导去慢速 HF”的陷阱。
3. 国内环境 (cn) 默认策略：
   - PyPI: 自动挑选最快可达的国内镜像（阿里云 → 清华 → 腾讯云），不再裸连海外 pypi.org；
   - Tokenizer / Eval 数据集 / SWE-smith: 优先直走 ModelScope，失败再回退 HuggingFace；
   - GitHub LFS: 优先 ModelScope 数据集源（若已配置）或镜像，兜底再走 GitHub LFS + 代理加速。
"""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import sys
import time
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

CN_PYPI_MIRRORS: List[Tuple[str, str]] = [
    ("aliyun", "https://mirrors.aliyun.com/pypi/simple/"),
    ("tuna", "https://pypi.tuna.tsinghua.edu.cn/simple/"),
    ("tencent", "https://mirrors.cloud.tencent.com/pypi/simple/"),
]

# 国内 GitHub HTTPS 代理候选（仅在直连 GitHub 失败或 REGION=cn 兜底时按需尝试）
CN_GITHUB_PROXIES: List[str] = [
    "https://gh-proxy.com/",
    "https://ghfast.top/",
]


def probe_url(url: str, timeout: float = 3.0) -> Dict[str, Any]:
    """轻量 HEAD 探测，返回 reachable / status / latency_ms。"""
    t0 = time.monotonic()
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "yuanji-sla-benchmark/net-region"},
        method="HEAD",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            ms = round((time.monotonic() - t0) * 1000, 1)
            return {"reachable": True, "status": resp.status, "latency_ms": ms}
    except urllib.error.HTTPError as exc:
        # 401/403/405 说明网络链路已连通服务端
        ms = round((time.monotonic() - t0) * 1000, 1)
        return {"reachable": True, "status": exc.code, "latency_ms": ms}
    except Exception as exc:
        return {"reachable": False, "error": str(exc)[:120], "latency_ms": None}


def detect_region(timeout: float = 3.0) -> Tuple[str, Dict[str, Any]]:
    """探测网络区域，返回 (region, probes_dict)，region 为 'cn' 或 'overseas'。"""
    explicit = os.environ.get("REGION", "").strip().lower()
    if explicit in ("cn", "china", "domestic", "zh"):
        return "cn", {"explicit": True, "region": "cn"}
    if explicit in ("overseas", "global", "intl", "us"):
        return "overseas", {"explicit": True, "region": "overseas"}

    hf_url = os.environ.get("HF_ENDPOINT", "https://huggingface.co").rstrip("/")
    ms_url = "https://modelscope.cn"

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        f_hf = pool.submit(probe_url, hf_url, timeout)
        f_ms = pool.submit(probe_url, ms_url, timeout)
        p_hf = f_hf.result()
        p_ms = f_ms.result()

    probes = {"huggingface": p_hf, "modelscope": p_ms, "hf_endpoint": hf_url}
    hf_ok = bool(p_hf.get("reachable"))
    ms_ok = bool(p_ms.get("reachable"))

    if ms_ok and not hf_ok:
        return "cn", probes
    if hf_ok and not ms_ok:
        return "overseas", probes
    if ms_ok and hf_ok:
        hf_ms = float(p_hf.get("latency_ms") or 9999.0)
        ms_ms = float(p_ms.get("latency_ms") or 9999.0)
        # 国内机器即使用弱代理连上 HF，ModelScope 延迟通常远低于 HF；
        # 只要 ModelScope 延迟 <= HF * 1.2（或都很快且配置了国内 hf-mirror），优先走国内 ModelScope
        if "hf-mirror" in hf_url:
            return "cn", probes
        return ("cn" if ms_ms <= hf_ms * 1.2 else "overseas"), probes

    # 两者都不可达（离线/内网环境），默认 cn 以避免盲等海外超时
    return "cn", probes


def choose_hub_order(env_var: str = "") -> Tuple[str, str]:
    """决定 ('modelscope', 'hf') 还是 ('hf', 'modelscope')。"""
    if env_var:
        raw = os.environ.get(env_var, "auto").strip().lower()
        if raw in ("ms", "modelscope"):
            return ("modelscope", "hf")
        if raw in ("hf", "huggingface", "transformers"):
            return ("hf", "modelscope")

    region, _ = detect_region()
    if region == "cn":
        return ("modelscope", "hf")
    return ("hf", "modelscope")


def select_pypi_index(region: Optional[str] = None, timeout: float = 2.5) -> str:
    """根据区域返回推荐的 PyPI index URL；海外返回空串（沿用默认 PyPI）。"""
    explicit = (
        os.environ.get("PIP_INDEX_URL", "").strip()
        or os.environ.get("UV_DEFAULT_INDEX", "").strip()
    )
    if explicit:
        return explicit

    if region is None:
        region, _ = detect_region(timeout=timeout)
    if region != "cn":
        return ""

    # 并发探测国内主流镜像，取延迟最低者
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(CN_PYPI_MIRRORS)) as pool:
        futs = {
            pool.submit(probe_url, url, timeout): (name, url)
            for name, url in CN_PYPI_MIRRORS
        }
        best_url = ""
        best_ms = 1e9
        for fut in concurrent.futures.as_completed(futs):
            _name, url = futs[fut]
            res = fut.result()
            if res.get("reachable"):
                ms = float(res.get("latency_ms") or 9999.0)
                if ms < best_ms:
                    best_ms = ms
                    best_url = url
    return best_url or CN_PYPI_MIRRORS[0][1]


def main() -> int:
    ap = argparse.ArgumentParser(description="探测网络区域并输出推荐国内/海外镜像配置")
    ap.add_argument("--shell", action="store_true", help="输出可被 bash eval 的环境变量赋值")
    ap.add_argument("--json", action="store_true", help="输出 JSON 格式结果")
    ap.add_argument("--pypi-only", action="store_true", help="仅输出推荐 PyPI index URL")
    ap.add_argument("--timeout", type=float, default=3.0, help="单次探测超时秒数")
    args = ap.parse_args()

    region, probes = detect_region(timeout=args.timeout)
    pypi_url = select_pypi_index(region=region, timeout=min(args.timeout, 2.5))
    hub_first = "modelscope" if region == "cn" else "hf"

    if args.pypi_only:
        print(pypi_url)
        return 0

    if args.json:
        print(json.dumps({
            "region": region,
            "pypi_index_url": pypi_url,
            "recommended_hub": hub_first,
            "probes": probes,
        }, ensure_ascii=False, indent=2))
        return 0

    if args.shell:
        print(f'DETECTED_REGION="{region}"')
        print(f'DETECTED_PYPI_INDEX="{pypi_url}"')
        print(f'DETECTED_HUB="{hub_first}"')
        return 0

    print(f"region={region} hub={hub_first} pypi={pypi_url or 'default'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
