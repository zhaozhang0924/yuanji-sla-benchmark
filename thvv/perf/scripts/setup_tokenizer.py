#!/usr/bin/env python3
"""下载/校验 tokenizer 并解析本地缓存目录（国内优先 ModelScope，海外优先 HuggingFace）。

优先级规则：
- 可通过环境变量 `TOKENIZER_SOURCE=modelscope|hf|auto` 或 `REGION=cn|overseas` 指定源；
- `auto` 模式下通过 `net_region.py` 并发对比 `modelscope.cn` 与 `huggingface.co` 延迟：
  * 国内环境（HF 不可达或 ModelScope 延迟更优）→ 优先 `modelscope`，失败回退 `transformers`；
  * 海外环境 → 优先 `transformers`（HuggingFace），失败回退 `modelscope`。
- 支持 `--print-local-path`：确保缓存就绪后，向 stdout 输出本地绝对目录路径，
  供 `perf/run.sh` 直接传给 `evalscope perf --tokenizer-path`，避免运行时再次访问 HuggingFace。
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Optional, Tuple

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

try:
    from net_region import choose_hub_order  # type: ignore
except Exception:
    choose_hub_order = None  # type: ignore

# 仅拉取 tokenizer 相关小文件，避免误拉几十 GB 模型权重
TOKENIZER_ALLOW_PATTERNS = [
    "*tokenizer*",
    "*vocab*",
    "*merges*",
    "*tiktoken*",
    "config.json",
    "special_tokens_map.json",
    "added_tokens.json",
    "chat_template*",
    "*.model",
    "*.py",
]

TOKENIZER_MARKER_FILES = (
    "tokenizer_config.json",
    "tokenizer.json",
    "tokenizer.model",
    "vocab.json",
    "tiktoken.model",
)


def _has_tokenizer_files(d: Path) -> bool:
    if not d.is_dir():
        return False
    return any((d / f).is_file() for f in TOKENIZER_MARKER_FILES)


def _choose_backends() -> Tuple[str, str]:
    if choose_hub_order is not None:
        hub_order = choose_hub_order("TOKENIZER_SOURCE")
        return tuple("transformers" if h == "hf" else "modelscope" for h in hub_order)  # type: ignore
    src = os.environ.get("TOKENIZER_SOURCE", "auto").strip().lower()
    region = os.environ.get("REGION", "").strip().lower()
    if src in ("ms", "modelscope") or region == "cn":
        return ("modelscope", "transformers")
    if src in ("hf", "huggingface", "transformers") or region == "overseas":
        return ("transformers", "modelscope")
    return ("modelscope", "transformers")


def find_cached_tokenizer_dir(name: str) -> Optional[str]:
    """在不触发联网的前提下，查找 tokenizer 本地缓存目录（兼容 ModelScope 与 HuggingFace 缓存）。"""
    if not name:
        return None
    p = Path(name)
    if p.is_dir():
        return str(p.resolve())

    # 1. 检查 ModelScope 本地缓存目录（无需额外依赖）
    ms_cache_roots = []
    if os.environ.get("MODELSCOPE_CACHE"):
        ms_cache_roots.append(Path(os.environ["MODELSCOPE_CACHE"]))
    ms_cache_roots.append(Path.home() / ".cache" / "modelscope")

    sanitized = name.replace(".", "___")
    for root in ms_cache_roots:
        for rel in (
            Path("hub") / "models" / name,
            Path("hub") / "models" / sanitized,
            Path("hub") / name,
            Path("hub") / sanitized,
            Path(name),
        ):
            cand = root / rel
            if _has_tokenizer_files(cand):
                return str(cand.resolve())

    # 2. 检查 HuggingFace 本地缓存目录
    try:
        from huggingface_hub import snapshot_download  # type: ignore

        local_dir = snapshot_download(
            repo_id=name,
            local_files_only=True,
            allow_patterns=TOKENIZER_ALLOW_PATTERNS,
        )
        if local_dir and _has_tokenizer_files(Path(local_dir)):
            return str(Path(local_dir).resolve())
    except Exception:
        pass

    # 3. 兜底检查 HF cache 目录下快照
    hf_hub_cache = Path(
        os.environ.get("HF_HUB_CACHE")
        or (Path(os.environ["HF_HOME"]) / "hub" if os.environ.get("HF_HOME") else Path.home() / ".cache" / "huggingface" / "hub")
    )
    repo_dir = hf_hub_cache / f"models--{name.replace('/', '--')}" / "snapshots"
    if repo_dir.is_dir():
        for snap in sorted(repo_dir.iterdir(), reverse=True):
            if _has_tokenizer_files(snap):
                return str(snap.resolve())

    return None


def _verify_local_load(target: str, mod_name: str = "transformers") -> bool:
    for m in (mod_name, "transformers", "modelscope"):
        try:
            mod = __import__(m)
            mod.AutoTokenizer.from_pretrained(target, trust_remote_code=True, local_files_only=True)
            return True
        except Exception:
            continue
    return False


def _download_via_modelscope(name: str) -> str:
    """优先仅拉取 tokenizer 文件（避免下载大模型权重），返回本地目录路径。"""
    try:
        from modelscope.hub.snapshot_download import snapshot_download  # type: ignore

        try:
            local_dir = snapshot_download(name, allow_file_pattern=TOKENIZER_ALLOW_PATTERNS)
        except TypeError:
            local_dir = snapshot_download(name, allow_patterns=TOKENIZER_ALLOW_PATTERNS)
        if local_dir and _has_tokenizer_files(Path(local_dir)):
            _verify_local_load(local_dir, "transformers")
            return str(Path(local_dir).resolve())
    except Exception:
        pass

    import modelscope  # type: ignore

    tok = modelscope.AutoTokenizer.from_pretrained(name, trust_remote_code=True)
    local_dir = getattr(tok, "name_or_path", "") or find_cached_tokenizer_dir(name) or ""
    if local_dir and Path(local_dir).is_dir():
        return str(Path(local_dir).resolve())
    return find_cached_tokenizer_dir(name) or name


def _download_via_transformers(name: str) -> str:
    try:
        from huggingface_hub import snapshot_download  # type: ignore

        local_dir = snapshot_download(
            repo_id=name,
            allow_patterns=TOKENIZER_ALLOW_PATTERNS,
        )
        if local_dir and _has_tokenizer_files(Path(local_dir)):
            _verify_local_load(local_dir, "transformers")
            return str(Path(local_dir).resolve())
    except Exception:
        pass

    import transformers  # type: ignore

    tok = transformers.AutoTokenizer.from_pretrained(name, trust_remote_code=True)
    local_dir = getattr(tok, "name_or_path", "") or find_cached_tokenizer_dir(name) or ""
    if local_dir and Path(local_dir).is_dir():
        return str(Path(local_dir).resolve())
    return find_cached_tokenizer_dir(name) or name


def resolve_local_tokenizer_dir(name: str, quiet: bool = False) -> Optional[str]:
    """确保 tokenizer 已本地缓存并返回本地目录路径（失败返回 None）。"""
    log_stream = sys.stderr if quiet else sys.stdout

    cached_dir = find_cached_tokenizer_dir(name)
    if cached_dir and _verify_local_load(cached_dir):
        print(f"[OK] {name} 已命中本地缓存 ({cached_dir})", file=log_stream)
        return cached_dir

    backends = _choose_backends()
    # 再检查是否可直接由某个后端本地加载
    for mod_name in backends:
        try:
            mod = __import__(mod_name)
            tok = mod.AutoTokenizer.from_pretrained(name, trust_remote_code=True, local_files_only=True)
            local_dir = getattr(tok, "name_or_path", "") or find_cached_tokenizer_dir(name) or name
            print(f"[OK] {name} 已命中本地缓存 (via {mod_name}: {local_dir})", file=log_stream)
            return local_dir
        except Exception:
            pass

    print(f"[info] 开始下载 {name} (顺序: {' -> '.join(backends)}) …", file=log_stream)
    errors = []
    for mod_name in backends:
        try:
            if mod_name == "modelscope":
                local_dir = _download_via_modelscope(name)
            else:
                local_dir = _download_via_transformers(name)
            print(f"[OK] {name} 下载完成并验证通过 (via {mod_name}: {local_dir})", file=log_stream)
            return local_dir
        except Exception as exc:
            errors.append(f"{mod_name}: {exc}")
            print(f"[warn] via {mod_name} 下载失败: {exc}", file=sys.stderr)

    print(
        f"[fail] 下载 tokenizer ({name}) 失败，请检查网络或设置 REGION=cn / TOKENIZER_SOURCE=modelscope / HF_ENDPOINT:",
        file=sys.stderr,
    )
    for err in errors:
        print(f"       - {err}", file=sys.stderr)
    return None


def main() -> int:
    ap = argparse.ArgumentParser(description="下载/校验 tokenizer（国内优先 ModelScope，海外优先 HuggingFace）")
    ap.add_argument(
        "tokenizer",
        nargs="?",
        default="",
        help="Tokenizer 仓库名或本地路径（默认取环境变量 TOKENIZER 或 zai-org/GLM-4.6）",
    )
    ap.add_argument(
        "--print-local-path",
        action="store_true",
        help="仅向 stdout 输出本地缓存路径（日志输出到 stderr，方便脚本捕获）",
    )
    args = ap.parse_args()

    tok_name = args.tokenizer.strip() or os.environ.get("TOKENIZER", "zai-org/GLM-4.6")
    if not args.print_local_path:
        print(f"[tokenizer] {tok_name}")

    local_dir = resolve_local_tokenizer_dir(tok_name, quiet=args.print_local_path)
    if not local_dir:
        return 1
    if args.print_local_path:
        print(local_dir)
    return 0


if __name__ == "__main__":
    sys.exit(main())
