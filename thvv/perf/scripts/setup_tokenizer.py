#!/usr/bin/env python3
"""下载/校验 tokenizer（兼容海外与国内网络）。

优先级规则：
- 可通过环境变量 `TOKENIZER_SOURCE=hf|modelscope|auto` 或 `REGION=overseas|cn` 指定源；
- `auto` 模式下先快速探测 HuggingFace（或 `$HF_ENDPOINT`）是否可达：
  * 可达（海外机器或已配置 HF 镜像）→ 优先 `transformers`（HuggingFace），失败回退 `modelscope`；
  * 不可达（无代理国内机器）→ 优先 `modelscope`，失败回退 `transformers`。
"""

import os
import sys
import urllib.error
import urllib.request

TOKENIZER_NAME = (sys.argv[1] if len(sys.argv) > 1 else "").strip() or os.environ.get(
    "TOKENIZER", "zai-org/GLM-4.6"
)


def _hf_reachable() -> bool:
    url = os.environ.get("HF_ENDPOINT", "https://huggingface.co").rstrip("/")
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "yuanji-sla-benchmark/setup_tokenizer"},
        method="HEAD",
    )
    try:
        with urllib.request.urlopen(req, timeout=3.5):
            return True
    except urllib.error.HTTPError:
        return True
    except Exception:
        return False


def _choose_backends():
    src = os.environ.get("TOKENIZER_SOURCE", "auto").strip().lower()
    region = os.environ.get("REGION", "").strip().lower()
    if src in ("hf", "huggingface", "transformers"):
        return ("transformers", "modelscope")
    if src == "modelscope":
        return ("modelscope", "transformers")
    if region == "overseas" or os.environ.get("HF_ENDPOINT"):
        return ("transformers", "modelscope")
    if region == "cn":
        return ("modelscope", "transformers")
    return ("transformers", "modelscope") if _hf_reachable() else ("modelscope", "transformers")


def _download_and_verify():
    """下载 tokenizer 并验证可加载（local_files_only=True）。"""
    backends = _choose_backends()
    # 先检查本地缓存是否已有
    for mod_name in backends:
        try:
            mod = __import__(mod_name)
            _ = mod.AutoTokenizer.from_pretrained(
                TOKENIZER_NAME, trust_remote_code=True, local_files_only=True
            )
            print(f"[OK] {TOKENIZER_NAME} 已命中本地缓存 (via {mod_name})")
            return True
        except Exception:
            pass

    print(f"[info] 开始下载 {TOKENIZER_NAME} (顺序: {' -> '.join(backends)}) …")
    errors = []
    for mod_name in backends:
        try:
            mod = __import__(mod_name)
            _ = mod.AutoTokenizer.from_pretrained(TOKENIZER_NAME, trust_remote_code=True)
            _ = mod.AutoTokenizer.from_pretrained(
                TOKENIZER_NAME, trust_remote_code=True, local_files_only=True
            )
            print(f"[OK] {TOKENIZER_NAME} 下载完成并验证通过 (via {mod_name})")
            return True
        except Exception as exc:
            errors.append(f"{mod_name}: {exc}")
            print(f"[warn] via {mod_name} 下载失败: {exc}", file=sys.stderr)

    print(f"[fail] 下载 tokenizer ({TOKENIZER_NAME}) 失败，请检查网络或设置 HF_ENDPOINT / TOKENIZER_SOURCE:", file=sys.stderr)
    for err in errors:
        print(f"       - {err}", file=sys.stderr)
    return False


def main():
    print(f"[tokenizer] {TOKENIZER_NAME}")
    if not _download_and_verify():
        sys.exit(1)


if __name__ == "__main__":
    main()
