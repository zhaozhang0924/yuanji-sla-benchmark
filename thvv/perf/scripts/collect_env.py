#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""采集并展示当前机器与压测环境信息（OS/CPU/RAM/GPU/网络区域/依赖/数据集状态）。

纯标准库实现，在安装第三方 Python 依赖之前也可直接运行。
海外/国内网络探测结果可用于自动决定 tokenizer 下载源（HuggingFace vs ModelScope）。
"""
from __future__ import annotations

import argparse
import datetime
import importlib.metadata
import json
import os
import platform
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional

SCRIPT_DIR = Path(__file__).resolve().parent
PERF_DIR = SCRIPT_DIR.parent
THVV_DIR = PERF_DIR.parent
REPO_ROOT = THVV_DIR.parent

LFS_POINTER_HEADER = "version https://git-lfs.github.com/spec/v1"
BUCKETS = ["1k", "9k", "16k", "32k", "64k", "128k", "200k", "512k", "1m"]
EVAL_REPO_MAP = {
    "arxivmath": "evalscope--arxivmath",
    "aime25": "evalscope--aime25",
    "gpqa_diamond": "AI-ModelScope--gpqa_diamond",
    "hle": "cais--hle",
    "tau2_bench": "evalscope--tau2-bench-data",
    "mmlu_pro": "TIGER-Lab--MMLU-Pro",
    "simple_qa": "evalscope--SimpleQA",
    "longbench_v2": "ZhipuAI--LongBench-v2",
    "live_code_bench": "evalscope--livecodebench_code_generation_lite_parquet",
    "swe_bench_verified_mini_agentic": "evalscope--swe-bench-verified-mini",
    "swe_bench_pro": "ScaleAI--SWE-bench_Pro",
    "math_vision": "evalscope--MathVision",
    "hallusion_bench": "lmms-lab--HallusionBench",
}


def _run_cmd(cmd: List[str], timeout: int = 5) -> str:
    try:
        out = subprocess.check_output(cmd, text=True, stderr=subprocess.STDOUT, timeout=timeout)
        return out.strip()
    except Exception:
        return ""


def _os_pretty_name() -> str:
    os_release = Path("/etc/os-release")
    if os_release.is_file():
        for line in os_release.read_text(encoding="utf-8", errors="ignore").splitlines():
            if line.startswith("PRETTY_NAME="):
                return line.split("=", 1)[1].strip().strip('"')
    return platform.platform()


def _cpu_model() -> str:
    cpuinfo = Path("/proc/cpuinfo")
    if cpuinfo.is_file():
        for line in cpuinfo.read_text(encoding="utf-8", errors="ignore").splitlines():
            if line.lower().startswith("model name"):
                return line.split(":", 1)[1].strip()
    mac = _run_cmd(["sysctl", "-n", "machdep.cpu.brand_string"])
    return mac or platform.processor() or "unknown"


def _memory_info_gb() -> Dict[str, Optional[float]]:
    meminfo = Path("/proc/meminfo")
    if meminfo.is_file():
        kv: Dict[str, int] = {}
        for line in meminfo.read_text(encoding="utf-8", errors="ignore").splitlines():
            parts = line.split()
            if len(parts) >= 2 and parts[1].isdigit():
                kv[parts[0].rstrip(":")] = int(parts[1])
        total = kv.get("MemTotal")
        avail = kv.get("MemAvailable", kv.get("MemFree"))
        return {
            "total_gb": round(total / 1024 / 1024, 2) if total else None,
            "available_gb": round(avail / 1024 / 1024, 2) if avail else None,
        }
    return {"total_gb": None, "available_gb": None}


def _gpu_info() -> List[Dict[str, Any]]:
    if not shutil.which("nvidia-smi"):
        return []
    out = _run_cmd([
        "nvidia-smi",
        "--query-gpu=name,memory.total,driver_version",
        "--format=csv,noheader,nounits",
    ])
    gpus: List[Dict[str, Any]] = []
    for line in out.splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) >= 3:
            gpus.append({
                "name": parts[0],
                "memory_mb": int(parts[1]) if parts[1].isdigit() else parts[1],
                "driver": parts[2],
            })
    return gpus


def _probe_url(url: str, timeout: float = 3.5) -> Dict[str, Any]:
    t0 = time.monotonic()
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "yuanji-sla-benchmark/env-probe"},
        method="HEAD",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            ms = round((time.monotonic() - t0) * 1000, 1)
            return {"reachable": True, "status": resp.status, "latency_ms": ms}
    except urllib.error.HTTPError as exc:
        # 401/403/405 仍说明网络可达
        ms = round((time.monotonic() - t0) * 1000, 1)
        return {"reachable": True, "status": exc.code, "latency_ms": ms}
    except Exception as exc:
        return {"reachable": False, "error": str(exc)[:120]}


def _collect_network(skip: bool) -> Dict[str, Any]:
    explicit_region = os.environ.get("REGION", "").strip().lower()
    hf_url = os.environ.get("HF_ENDPOINT", "https://huggingface.co").rstrip("/")
    if skip:
        return {
            "skipped": True,
            "detected_region": explicit_region or "unknown",
            "hf_endpoint": hf_url,
        }
    probes = {
        "github": _probe_url("https://github.com"),
        "pypi": _probe_url("https://pypi.org/simple/"),
        "huggingface": _probe_url(hf_url),
        "modelscope": _probe_url("https://modelscope.cn"),
    }
    hf_ok = probes["huggingface"]["reachable"]
    ms_ok = probes["modelscope"]["reachable"]
    if explicit_region in ("overseas", "cn"):
        region = explicit_region
    elif hf_ok and not ms_ok:
        region = "overseas"
    elif ms_ok and not hf_ok:
        region = "cn"
    elif hf_ok and ms_ok:
        hf_ms = probes["huggingface"].get("latency_ms", 9999)
        ms_ms = probes["modelscope"].get("latency_ms", 9999)
        region = "overseas" if hf_ms <= ms_ms else "cn"
    else:
        region = "unknown"

    return {
        "detected_region": region,
        "recommended_tokenizer_source": "hf" if (region == "overseas" or hf_ok) else "modelscope",
        "hf_endpoint": hf_url,
        "probes": probes,
    }


def _pkg_version(name: str) -> Optional[str]:
    try:
        return importlib.metadata.version(name)
    except Exception:
        return None


def _dataset_status() -> Dict[str, Dict[str, Any]]:
    ds_dir = PERF_DIR / "datasets_clean"
    out: Dict[str, Dict[str, Any]] = {}
    for b in BUCKETS:
        p = ds_dir / f"perf_zh_{b}.jsonl"
        if not p.is_file():
            out[b] = {"status": "missing", "size_mb": 0.0}
            continue
        sz = p.stat().st_size
        is_ptr = False
        if sz <= 1024:
            head = p.read_text(encoding="utf-8", errors="ignore")[:80]
            if head.startswith(LFS_POINTER_HEADER):
                is_ptr = True
        if is_ptr:
            out[b] = {"status": "lfs_pointer", "size_mb": 0.0}
        else:
            out[b] = {"status": "ready", "size_mb": round(sz / 1024 / 1024, 2)}
    return out


def _eval_env_status() -> Dict[str, Any]:
    candidates = [
        Path(os.environ["THVV_EVAL_PYTHON"]) if os.environ.get("THVV_EVAL_PYTHON") else None,
        REPO_ROOT / ".venv-eval" / "bin" / "python",
        Path("/opt/venvs/eval/bin/python"),
    ]
    eval_py = next((p for p in candidates if p is not None and p.is_file()), None)
    evalscope_ver = None
    if eval_py:
        evalscope_ver = _run_cmd([
            str(eval_py), "-c",
            "import importlib.metadata as m; print(m.version('evalscope'))"
        ]) or None
    repos_dir = THVV_DIR / "eval" / "datasets" / "repos"
    ds_status: Dict[str, str] = {}
    for key, dir_name in EVAL_REPO_MAP.items():
        ds_status[key] = "cached" if (repos_dir / dir_name / ".mirror_complete").is_file() else "not_cached"
    return {
        "python": str(eval_py) if eval_py else None,
        "evalscope": evalscope_ver,
        "datasets": ds_status,
    }


def _config_status() -> Dict[str, Any]:
    env_file = THVV_DIR / "configs" / ".env"
    file_vars: Dict[str, str] = {}
    if env_file.is_file():
        for line in env_file.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, _, v = line.partition("=")
            file_vars[k.strip()] = v.strip().strip('"').strip("'")

    def _effective(k: str) -> str:
        return os.environ.get(k) or file_vars.get(k, "")

    api_key = _effective("API_KEY")
    return {
        "env_file_exists": env_file.is_file(),
        "API_URL": _effective("API_URL") or None,
        "API_KEY_set": bool(api_key and api_key != "your-api-key-here"),
        "MODEL_NAME": _effective("MODEL_NAME") or None,
        "PROTOCOL": _effective("PROTOCOL") or "openai",
        "TOKENIZER": _effective("TOKENIZER") or None,
    }


def collect(skip_network: bool = False) -> Dict[str, Any]:
    disk = shutil.disk_usage(str(PERF_DIR))
    info: Dict[str, Any] = {
        "timestamp_utc": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "hostname": socket.gethostname(),
        "in_docker": Path("/.dockerenv").exists(),
        "system": {
            "os": _os_pretty_name(),
            "kernel": platform.release(),
            "arch": platform.machine(),
            "cpu_model": _cpu_model(),
            "cpu_cores": os.cpu_count(),
            "memory": _memory_info_gb(),
            "disk_free_gb": round(disk.free / 1024 / 1024 / 1024, 2),
            "disk_total_gb": round(disk.total / 1024 / 1024 / 1024, 2),
            "gpus": _gpu_info(),
        },
        "tools": {
            "python": platform.python_version(),
            "pip": _run_cmd([sys.executable, "-m", "pip", "--version"]) or None,
            "git": _run_cmd(["git", "--version"]) or None,
            "git_lfs": _run_cmd(["git-lfs", "--version"]) if shutil.which("git-lfs") else None,
            "evalscope_cli": shutil.which("evalscope"),
        },
        "python_packages": {
            pkg: _pkg_version(pkg)
            for pkg in ("evalscope", "transformers", "modelscope", "tiktoken", "openpyxl", "matplotlib", "openai")
        },
        "network": _collect_network(skip_network),
        "datasets": _dataset_status(),
        "eval": _eval_env_status(),
        "config": _config_status(),
    }
    return info


def print_summary(info: Dict[str, Any]) -> None:
    sys_i = info["system"]
    mem = sys_i["memory"]
    net = info["network"]
    gpus = sys_i["gpus"]

    print("=== 机器与压测环境信息 ===")
    print(f"  时间(UTC): {info['timestamp_utc']}")
    print(f"  主机名   : {info['hostname']} ({'Docker 容器内' if info.get('in_docker') else '宿主机'})")
    print(f"  操作系统 : {sys_i['os']} ({sys_i['arch']}, kernel {sys_i['kernel']})")
    print(f"  CPU      : {sys_i['cpu_model']} ({sys_i['cpu_cores']} cores)")
    if mem.get("total_gb") is not None:
        print(f"  内存     : {mem['available_gb']} GB 可用 / {mem['total_gb']} GB 总计")
    print(f"  磁盘     : {sys_i['disk_free_gb']} GB 可用 / {sys_i['disk_total_gb']} GB 总计")
    if gpus:
        gpu_desc = ", ".join(f"{g['name']} ({g['memory_mb']} MiB)" for g in gpus)
        print(f"  GPU      : {len(gpus)}x {gpu_desc} [driver {gpus[0]['driver']}]")
    else:
        print("  GPU      : 未检测到 NVIDIA GPU（作为压测施压机无需 GPU）")

    print("\n--- 工具与依赖 ---")
    print(f"  Python   : {info['tools']['python']}")
    print(f"  git-lfs  : {info['tools']['git_lfs'] or '未安装（内置 Python 下载器可免 git-lfs 拉取数据集）'}")
    pkgs = info["python_packages"]
    for k in ("evalscope", "transformers", "modelscope", "tiktoken", "openpyxl"):
        print(f"  {k:<12}: {pkgs.get(k) or '未安装'}")

    print("\n--- 网络与区域 ---")
    print(f"  识别区域 : {net.get('detected_region')} (推荐 tokenizer 源: {net.get('recommended_tokenizer_source', 'auto')})")
    for name, p in net.get("probes", {}).items():
        if p.get("reachable"):
            print(f"  {name:<12}: ✓ 可达 ({p.get('latency_ms')} ms, HTTP {p.get('status')})")
        else:
            print(f"  {name:<12}: ✗ 不可达 ({p.get('error', '')})")

    print("\n--- 性能压测数据集 (thvv/perf/datasets_clean) ---")
    ready = [b for b, s in info["datasets"].items() if s["status"] == "ready"]
    ptrs = [b for b, s in info["datasets"].items() if s["status"] == "lfs_pointer"]
    miss = [b for b, s in info["datasets"].items() if s["status"] == "missing"]
    print(f"  已就绪 ({len(ready)}/9): {' '.join(ready) if ready else '无'}")
    if ptrs:
        print(f"  仅指针 ({len(ptrs)}/9): {' '.join(ptrs)}  ← 运行 setup --all 可补全")
    if miss:
        print(f"  缺失   ({len(miss)}/9): {' '.join(miss)}")

    ev = info.get("eval") or {}
    print("\n--- 质量评测环境与数据集 (eval) ---")
    if ev.get("python"):
        print(f"  独立环境 : ✓ {ev['python']} (evalscope={ev.get('evalscope') or '未安装'})")
    else:
        print("  独立环境 : 未初始化（运行 setup --all 自动安装）")
    ev_ds = ev.get("datasets") or {}
    ev_cached = [k for k, v in ev_ds.items() if v == "cached"]
    ev_miss = [k for k, v in ev_ds.items() if v != "cached"]
    print(f"  已缓存 ({len(ev_cached)}/{len(ev_ds)}): {' '.join(ev_cached) if ev_cached else '无'}")
    if ev_miss:
        print(f"  未缓存 ({len(ev_miss)}/{len(ev_ds)}): {' '.join(ev_miss)}")


def main() -> int:
    ap = argparse.ArgumentParser(description="采集机器与压测环境信息")
    ap.add_argument("--out", default="", help="将环境信息 JSON 写入指定路径")
    ap.add_argument("--json", action="store_true", help="直接向标准输出打印 JSON")
    ap.add_argument("--skip-network", action="store_true", help="跳过网络连通性探测")
    args = ap.parse_args()

    info = collect(skip_network=args.skip_network)
    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(info, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if args.json:
        print(json.dumps(info, ensure_ascii=False, indent=2))
    else:
        print_summary(info)
        if args.out:
            print(f"\n[env] 环境信息已保存至: {Path(args.out).resolve()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
