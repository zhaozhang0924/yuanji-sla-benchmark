#!/usr/bin/env python3
"""THVV / Yuanji SLA Benchmark — 统一 CLI 入口。

用法:
  python3 thvv/cli.py setup [--all] [--buckets "1k 9k"] [--with-eval]
  python3 thvv/cli.py env-info [--json] [--out path]
  python3 thvv/cli.py perf bench-all --url <API_URL> --api-key <KEY> --model <MODEL>
  python3 thvv/cli.py perf bench 1k 20 1 --url <API_URL> --api-key <KEY> --model <MODEL>
  python3 thvv/cli.py perf report --run-dir <DIR>
  python3 thvv/cli.py eval bench arxivmath
  python3 thvv/cli.py eval list
  python3 thvv/cli.py check
  python3 thvv/cli.py install

配置方式（优先级: CLI 参数 > 环境变量 > .env 文件）:
  1. CLI 参数            — --url / --api-key / --model / --protocol / --tokenizer / --buckets ...
  2. 环境变量            — export API_URL=... API_KEY=... MODEL_NAME=...
  3. thvv/configs/.env   — 持久化配置
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Tuple

_PKG_DIR = Path(__file__).resolve().parent
_ROOT_DIR = _PKG_DIR.parent

# CLI 参数 → 环境变量映射（优先级高于环境变量与 .env）
_PERF_FLAG_TO_ENV: Dict[str, str] = {
    "--url": "API_URL",
    "--api-url": "API_URL",
    "--api-key": "API_KEY",
    "--model": "MODEL_NAME",
    "--protocol": "PROTOCOL",
    "--tokenizer": "TOKENIZER",
    "--buckets": "BUCKETS",
    "--concurrency": "CONCURRENCY_LADDER",
    "--concurrency-ladder": "CONCURRENCY_LADDER",
    "--cooldown": "BUCKET_COOLDOWN",
    "--sr-min": "SUCCESS_RATE_MIN",
    "--success-rate-min": "SUCCESS_RATE_MIN",
    "--admission-model": "ADMISSION_MODEL",
    "--admission-ratio": "ADMISSION_RATIO",
    "--client": "CLIENT",
    "--provider": "PROVIDER",
    "--temperature": "TEMPERATURE",
    "--warmup-num": "WARMUP_NUM",
    "--tpm-budget": "TPM_BUDGET",
    "--region": "REGION",
    "--tokenizer-source": "TOKENIZER_SOURCE",
}

_EVAL_FLAG_TO_ENV: Dict[str, str] = {
    "--url": "API_URL",
    "--api-url": "API_URL",
    "--api-key": "API_KEY",
    "--model": "MODEL_NAME",
    "--provider": "PROVIDER",
    "--region": "REGION",
}


def _load_env() -> None:
    """加载 thvv/configs/.env 到环境变量（不覆盖已有的环境变量）"""
    env_file = _PKG_DIR / "configs" / ".env"
    if not env_file.exists():
        return
    for line in env_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        key = key.strip()
        if key.startswith("export "):
            key = key[len("export "):].strip()
        val = val.strip().strip('"').strip("'")
        if key and not os.environ.get(key):
            os.environ[key] = val


def _extract_flags(args: List[str], mapping: Dict[str, str], skip_subcmd: str = "") -> Tuple[List[str], Dict[str, str]]:
    """提取 CLI 覆盖参数为环境变量，剩余位置参数透传给 quickstart.sh。"""
    if skip_subcmd and args and args[0] == skip_subcmd:
        return args, {}
    rest: List[str] = []
    overrides: Dict[str, str] = {}
    i = 0
    while i < len(args):
        tok = args[i]
        matched = False
        for flag, env_key in mapping.items():
            if tok == flag:
                if i + 1 >= len(args):
                    raise SystemExit(f"参数错误: {flag} 缺少取值")
                overrides[env_key] = args[i + 1]
                i += 2
                matched = True
                break
            if tok.startswith(flag + "="):
                overrides[env_key] = tok.split("=", 1)[1]
                i += 1
                matched = True
                break
        if not matched:
            rest.append(tok)
            i += 1
    return rest, overrides


def _extract_perf_flags(args: List[str]) -> Tuple[List[str], Dict[str, str]]:
    return _extract_flags(args, _PERF_FLAG_TO_ENV, skip_subcmd="report")


def _run_quickstart(cmd: str, args: List[str], extra_env: Dict[str, str] | None = None) -> int:
    quickstart = _PKG_DIR / "quickstart.sh"
    if not quickstart.exists():
        print(f"错误: {quickstart} 不存在", file=sys.stderr)
        return 1
    env = dict(os.environ)
    if extra_env:
        env.update(extra_env)
    return subprocess.call(["bash", str(quickstart), cmd, *args], env=env)


def _run_subcommand(cmd: str, args: List[str]) -> int:
    """perf / eval — 委托给 quickstart.sh

    对 perf 和 eval 做参数简化：
      cli.py perf 1k 20 1   → quickstart.sh perf bench 1k 20 1
      cli.py perf all       → quickstart.sh perf bench-all
      cli.py perf report    → quickstart.sh perf report
      cli.py eval arxivmath → quickstart.sh eval bench arxivmath
      cli.py eval list      → quickstart.sh eval list
    """
    extra_env: Dict[str, str] = {}
    if cmd == "perf":
        args, extra_env = _extract_perf_flags(args)
        if args:
            if args[0] in ("bench", "bench-all", "report", "check"):
                pass
            elif args[0] == "all":
                args = ["bench-all"] + args[1:]
            else:
                args = ["bench"] + args
    elif cmd == "eval":
        args, extra_env = _extract_flags(args, _EVAL_FLAG_TO_ENV)
        if args and args[0] not in ("bench", "list", "check"):
            args = ["bench"] + args
    return _run_quickstart(cmd, args, extra_env=extra_env)


def _help() -> int:
    print("""Yuanji SLA Benchmark (THVV) — 统一 CLI

用法: python3 thvv/cli.py <command> [args...]

核心流程（新机器两步开跑）:
  1. setup     一键初始化（默认 perf；--all 同时安装 perf + 独立 eval 全部环境与数据集）
               python3 thvv/cli.py setup --all              # 全量：perf(1k~1m) + 独立 eval 环境与质量数据集
               python3 thvv/cli.py setup                    # 仅 perf（1k~512k + 分词器 + 环境信息）
               python3 thvv/cli.py setup --buckets "1k 9k"  # 仅拉取指定性能档位

  2. perf      一键性能压测（支持 CLI 参数直接覆盖，无需手动改 .env）
               python3 thvv/cli.py perf bench-all \\
                 --url https://api.xxx.com/v1/chat/completions \\
                 --api-key sk-xxx --model deepseek-v4.1-flash
               python3 thvv/cli.py perf bench 1k 20 1 --url ... --api-key ... --model ...
               python3 thvv/cli.py perf report --run-dir thvv/perf/results/_group_<ts>

常用辅助命令:
  env-info     采集并打印机器/网络/依赖/数据集信息（支持 --json / --out）
  check        检查依赖、配置与数据集就绪状态
  install      安装 perf + eval 全部 Python 依赖
  eval         效果评测（如 python3 thvv/cli.py eval list / eval bench arxivmath）

perf 支持的 CLI 覆盖参数（优先级: CLI 参数 > 环境变量 > thvv/configs/.env）:
  --url / --api-key / --model / --protocol (openai|anthropic) / --tokenizer
  --buckets / --concurrency / --cooldown / --sr-min / --warmup-num / --tpm-budget
  --admission-model / --admission-ratio / --client / --temperature / --region
""")
    return 0


def main(argv: List[str] | None = None) -> int:
    _load_env()
    args = argv if argv is not None else sys.argv[1:]

    if not args or args[0] in ("-h", "--help", "help"):
        return _help()

    cmd = args[0]
    rest = args[1:]

    if cmd in ("perf", "eval"):
        return _run_subcommand(cmd, rest)
    if cmd in ("setup", "env-info", "check", "install"):
        return _run_quickstart(cmd, rest)

    print(f"未知命令: {cmd}", file=sys.stderr)
    print("可用命令: setup, env-info, perf, eval, check, install", file=sys.stderr)
    print("详细用法: python3 thvv/cli.py --help", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
