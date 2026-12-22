#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""下载并校验性能压测数据集（支持 ModelScope 镜像 + 多线程并发 + 国内 GitHub 加速 + 免 git-lfs）。

工作方式：
1. 扫描 datasets_clean/perf_zh_<bucket>.jsonl，自动识别哪些仍是 Git LFS 指针文件。
2. 按以下优先级自动下载（默认 4 线程并发 + 失败自动重试 + SHA256 严格校验）：
   - 策略 1：`--base-url` / `DATASET_BASE_URL` 自定义镜像基地址直下；
   - 策略 2：`--ms-repo` / `DATASET_MS_REPO` ModelScope 数据集仓库下载（国内推荐，支持 SDK 与直链）；
   - 策略 3：海外环境且装有 `git-lfs` 时优先 `git lfs pull`；国内环境（REGION=cn）默认跳过阻塞式 git-lfs，
             直接走多线程内置 Git LFS 客户端（支持 `GITHUB_MIRROR` / 国内代理回退）。
3. 下载完成后逐文件校验字节大小与 SHA256，原子替换指针文件。
"""
from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Dict, List, Optional, Tuple

SCRIPT_DIR = Path(__file__).resolve().parent
PERF_DIR = SCRIPT_DIR.parent
REPO_ROOT = PERF_DIR.parent.parent

if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

try:
    from net_region import CN_GITHUB_PROXIES, detect_region  # type: ignore
except Exception:
    CN_GITHUB_PROXIES = ["https://gh-proxy.com/", "https://ghfast.top/"]

    def detect_region(timeout: float = 3.0):  # type: ignore
        return (os.environ.get("REGION", "").strip().lower() or "overseas"), {}


DEFAULT_REPO_URL = "https://github.com/zhaozhang0924/yuanji-sla-benchmark.git"
DEFAULT_BUCKETS = ["1k", "9k", "16k", "32k", "64k", "128k", "200k", "512k"]
ALL_BUCKETS = DEFAULT_BUCKETS + ["1m"]

LFS_POINTER_HEADER = "version https://git-lfs.github.com/spec/v1"


def parse_lfs_pointer(path: Path) -> Optional[Tuple[str, int]]:
    """若文件是 Git LFS 指针，返回 (sha256_oid, size_bytes)；否则返回 None。"""
    if not path.is_file():
        return None
    try:
        if path.stat().st_size > 1024:
            return None
        text = path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return None
    if not text.startswith(LFS_POINTER_HEADER):
        return None
    oid = None
    size = None
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("oid sha256:"):
            oid = line.split("sha256:", 1)[1].strip()
        elif line.startswith("size "):
            try:
                size = int(line.split(" ", 1)[1].strip())
            except ValueError:
                pass
    if oid and size is not None:
        return oid, size
    return None


def is_valid_dataset(path: Path) -> bool:
    """判断数据集文件是否已真实下载（存在、非 LFS 指针且大于 1KB）。"""
    if not path.is_file():
        return False
    if parse_lfs_pointer(path) is not None:
        return False
    return path.stat().st_size > 1024


def detect_repo_url(explicit_repo: str = "") -> str:
    if explicit_repo:
        if explicit_repo.startswith(("http://", "https://", "git@")):
            return explicit_repo
        return f"https://github.com/{explicit_repo.strip('/')}.git"
    env_repo = os.environ.get("DATASET_REPO", "").strip()
    if env_repo:
        return detect_repo_url(env_repo)
    try:
        out = subprocess.check_output(
            ["git", "-C", str(REPO_ROOT), "remote", "get-url", "origin"],
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
        if out:
            return out
    except Exception:
        pass
    return DEFAULT_REPO_URL


def parse_github_owner_repo(repo_url: str) -> Optional[Tuple[str, str]]:
    """从 HTTPS 或 SSH GitHub URL 提取 (owner, repo)。"""
    m = re.match(r"^https?://github\.com/([^/]+)/([^/]+?)(?:\.git)?/?$", repo_url)
    if m:
        return m.group(1), m.group(2)
    m = re.match(r"^git@github\.com:([^/]+)/([^/]+?)(?:\.git)?$", repo_url)
    if m:
        return m.group(1), m.group(2)
    return None


def try_git_lfs_pull(dataset_dir: Path, buckets: List[str]) -> bool:
    """若系统装有 git-lfs 且在 git 仓库内，尝试用 git lfs pull 拉取指定档位。"""
    if not shutil.which("git-lfs"):
        return False
    if not (REPO_ROOT / ".git").exists():
        return False
    try:
        rel_dir = dataset_dir.resolve().relative_to(REPO_ROOT.resolve())
    except ValueError:
        return False
    includes = ",".join(f"{rel_dir.as_posix()}/perf_zh_{b}.jsonl" for b in buckets)
    print(f"[datasets] 检测到 git-lfs，尝试拉取: {includes}", flush=True)
    cmd = ["git", "-C", str(REPO_ROOT), "lfs", "pull", f"--include={includes}"]
    ret = subprocess.call(cmd)
    return ret == 0


def _build_github_proxy_urls(raw_url: str, region: str) -> List[str]:
    """生成候选 URL 列表：显式 GITHUB_MIRROR 优先；国内环境追加代理回退。"""
    urls: List[str] = []
    custom_mirror = os.environ.get("GITHUB_MIRROR", "").strip()
    if custom_mirror:
        prefix = custom_mirror.rstrip("/") + "/"
        urls.append(prefix + raw_url)
    if region == "cn":
        # 国内环境优先尝试代理加速（若为 github.com 链接），再回退直连
        if raw_url.startswith("https://github.com/") or raw_url.startswith("https://objects.githubusercontent.com/"):
            for p in CN_GITHUB_PROXIES:
                cand = p.rstrip("/") + "/" + raw_url
                if cand not in urls:
                    urls.append(cand)
        urls.append(raw_url)
    else:
        urls.append(raw_url)
    return urls


def lfs_batch_https(
    repo_url: str,
    objects: List[Dict[str, object]],
    region: str = "overseas",
) -> Optional[Dict[str, dict]]:
    """通过公开 HTTPS Git LFS Batch API 获取下载链接（无需鉴权；国内支持代理回退）。"""
    owner_repo = parse_github_owner_repo(repo_url)
    if owner_repo:
        owner, repo = owner_repo
        raw_batch_url = f"https://github.com/{owner}/{repo}.git/info/lfs/objects/batch"
    else:
        base = repo_url.rstrip("/")
        if not base.endswith(".git"):
            base += ".git"
        raw_batch_url = f"{base}/info/lfs/objects/batch"

    body = json.dumps({
        "operation": "download",
        "transfers": ["basic"],
        "objects": objects,
    }).encode("utf-8")

    # Batch API 先试直连，国内失败时再试代理
    cand_urls = [raw_batch_url]
    if region == "cn":
        custom_mirror = os.environ.get("GITHUB_MIRROR", "").strip()
        if custom_mirror:
            cand_urls.insert(0, custom_mirror.rstrip("/") + "/" + raw_batch_url)
        for p in CN_GITHUB_PROXIES:
            cand_urls.append(p.rstrip("/") + "/" + raw_batch_url)

    for batch_url in cand_urls:
        req = urllib.request.Request(
            batch_url,
            data=body,
            headers={
                "Accept": "application/vnd.git-lfs+json",
                "Content-Type": "application/vnd.git-lfs+json",
                "User-Agent": "yuanji-sla-benchmark/fetch_datasets",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            objs = {o["oid"]: o for o in data.get("objects", [])}
            if objs:
                return objs
        except Exception as exc:
            print(f"  [warn] HTTPS Git LFS Batch 请求失败 ({batch_url}): {exc}", file=sys.stderr)
    return None


def lfs_batch_ssh(repo_url: str, objects: List[Dict[str, object]]) -> Optional[Dict[str, dict]]:
    """私有仓库兜底：通过 SSH git-lfs-authenticate 获取临时令牌并请求 Batch API。"""
    owner_repo = parse_github_owner_repo(repo_url)
    if not owner_repo:
        return None
    owner, repo = owner_repo
    ssh_cmd_env = os.environ.get("GIT_SSH_COMMAND", "").strip()
    if not ssh_cmd_env:
        try:
            ssh_cmd_env = subprocess.check_output(
                ["git", "config", "--get", "core.sshCommand"],
                text=True,
                stderr=subprocess.DEVNULL,
            ).strip()
        except Exception:
            ssh_cmd_env = ""
    base_cmd = ssh_cmd_env.split() if ssh_cmd_env else ["ssh"]
    cmd = base_cmd + ["git@github.com", "git-lfs-authenticate", f"{owner}/{repo}.git", "download"]
    try:
        raw = subprocess.check_output(cmd, text=True, stderr=subprocess.PIPE, timeout=20)
        auth = json.loads(raw)
        url = auth["href"].rstrip("/") + "/objects/batch"
        headers = dict(auth.get("header", {}))
        headers["Accept"] = "application/vnd.git-lfs+json"
        headers["Content-Type"] = "application/vnd.git-lfs+json"
        body = json.dumps({
            "operation": "download",
            "transfers": ["basic"],
            "objects": objects,
        }).encode("utf-8")
        req = urllib.request.Request(url, data=body, headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return {o["oid"]: o for o in data.get("objects", [])}
    except Exception as exc:
        print(f"  [warn] SSH Git LFS Batch 请求失败: {exc}", file=sys.stderr)
        return None


def download_file(
    url: str,
    dest: Path,
    headers: Optional[Dict[str, str]] = None,
    expected_size: Optional[int] = None,
    expected_sha256: Optional[str] = None,
    retries: int = 3,
) -> float:
    """下载单个文件并校验大小/SHA256，支持重试，返回平均速率 (MB/s)。"""
    tmp_path = dest.with_suffix(dest.suffix + f".{os.getpid()}.tmp")
    last_exc: Optional[Exception] = None

    for attempt in range(1, retries + 1):
        req_headers = {"User-Agent": "yuanji-sla-benchmark/fetch_datasets"}
        if headers:
            req_headers.update(headers)
        req = urllib.request.Request(url, headers=req_headers)
        h = hashlib.sha256()
        downloaded = 0
        last_pct = -1
        t0 = time.monotonic()
        try:
            with urllib.request.urlopen(req, timeout=180) as resp, open(tmp_path, "wb") as out:
                total = expected_size
                if total is None:
                    cl = resp.headers.get("Content-Length")
                    if cl and cl.isdigit():
                        total = int(cl)
                while True:
                    chunk = resp.read(1024 * 1024)
                    if not chunk:
                        break
                    out.write(chunk)
                    h.update(chunk)
                    downloaded += len(chunk)
                    if total and total > 0:
                        pct = int(downloaded * 100 / total)
                        if pct >= last_pct + 25 or pct == 100:
                            elapsed = max(time.monotonic() - t0, 1e-3)
                            speed = (downloaded / 1024 / 1024) / elapsed
                            print(
                                f"    ... {dest.name}: {downloaded / 1024 / 1024:.1f} / "
                                f"{total / 1024 / 1024:.1f} MB ({pct}%, {speed:.1f} MB/s)",
                                flush=True,
                            )
                            last_pct = pct
            if expected_size is not None and downloaded != expected_size:
                raise RuntimeError(f"文件大小不匹配: 实得 {downloaded}, 预期 {expected_size}")
            if expected_sha256 is not None and h.hexdigest() != expected_sha256:
                raise RuntimeError(f"SHA256 校验失败: 实得 {h.hexdigest()}, 预期 {expected_sha256}")
            os.replace(tmp_path, dest)
            elapsed = max(time.monotonic() - t0, 1e-3)
            return (downloaded / 1024 / 1024) / elapsed
        except Exception as exc:
            last_exc = exc
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)
            if attempt < retries:
                wait = min(2 ** attempt, 8)
                print(
                    f"    [retry {attempt}/{retries}] {dest.name} 失败 ({exc})，{wait}s 后重试...",
                    file=sys.stderr,
                    flush=True,
                )
                time.sleep(wait)
    raise RuntimeError(f"{dest.name} 下载失败: {last_exc}")


def _verify_file(path: Path, ptr: Optional[Tuple[str, int]]) -> bool:
    if not path.is_file():
        return False
    if ptr is None:
        return path.stat().st_size > 1024
    expected_sha, expected_size = ptr
    if path.stat().st_size != expected_size:
        return False
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(4 * 1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest() == expected_sha


def download_from_modelscope(
    ms_repo: str,
    targets: List[Tuple[str, Path, Optional[Tuple[str, int]]]],
    workers: int = 4,
    subdir: str = "",
) -> List[Tuple[str, Path, Optional[Tuple[str, int]]]]:
    """从 ModelScope 公开数据集仓库并发下载性能压测数据集，返回未成功的列表。"""
    print(f"[datasets] 使用 ModelScope 数据集源并发下载 ({ms_repo}, workers={workers}) ...", flush=True)
    sub = subdir.strip("/")

    def _fetch_one(item: Tuple[str, Path, Optional[Tuple[str, int]]]) -> Optional[Tuple[str, Path, Optional[Tuple[str, int]]]]:
        b, dest, ptr = item
        candidates = [f"{sub}/{dest.name}" if sub else dest.name]
        if not sub:
            candidates.append(f"datasets_clean/{dest.name}")

        # 优先直链下载（零 SDK 开销、原生多线程 + 进度显示）
        for rel in candidates:
            url = f"https://modelscope.cn/datasets/{ms_repo}/resolve/master/{rel}"
            try:
                speed = download_file(
                    url,
                    dest,
                    expected_size=ptr[1] if ptr else None,
                    expected_sha256=ptr[0] if ptr else None,
                    retries=2,
                )
                print(f"  ✓ {dest.name} 已从 ModelScope 下载并校验 ({speed:.1f} MB/s)", flush=True)
                return None
            except Exception:
                continue

        # 兜底尝试 modelscope Python SDK（支持需要鉴权或特殊分支的数据集）
        try:
            from modelscope.hub.file_download import dataset_file_download  # type: ignore

            for rel in candidates:
                try:
                    cached = dataset_file_download(dataset_id=ms_repo, file_path=rel)
                    if cached and Path(cached).is_file():
                        tmp = dest.with_suffix(dest.suffix + ".ms.tmp")
                        shutil.copy2(cached, tmp)
                        if _verify_file(tmp, ptr):
                            os.replace(tmp, dest)
                            print(f"  ✓ {dest.name} 已通过 ModelScope SDK 下载并校验", flush=True)
                            return None
                        tmp.unlink(missing_ok=True)
                except Exception:
                    continue
        except Exception:
            pass

        print(f"  [warn] ModelScope ({ms_repo}) 未找到或下载失败: {dest.name}", file=sys.stderr)
        return item

    remaining: List[Tuple[str, Path, Optional[Tuple[str, int]]]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, min(workers, len(targets)))) as pool:
        for res in pool.map(_fetch_one, targets):
            if res is not None:
                remaining.append(res)
    return remaining


def pointer_from_backup_dir(path: Path) -> Optional[Tuple[str, int]]:
    """Docker 镜像内置指针兜底：当宿主机挂载空目录覆盖 datasets_clean 时仍可读取原始 LFS 指针。"""
    backup = PERF_DIR / "datasets_pointers" / path.name
    if backup.is_file():
        return parse_lfs_pointer(backup)
    return None


def pointer_from_git(path: Path) -> Optional[Tuple[str, int]]:
    """当本地文件缺失或被清空时，尝试从 git HEAD 读取原始 LFS 指针。"""
    try:
        rel = path.resolve().relative_to(REPO_ROOT.resolve()).as_posix()
        text = subprocess.check_output(
            ["git", "-C", str(REPO_ROOT), "show", f"HEAD:{rel}"],
            text=True,
            stderr=subprocess.DEVNULL,
        )
    except Exception:
        return None
    if not text.startswith(LFS_POINTER_HEADER):
        return None
    oid = size = None
    for line in text.splitlines():
        if line.startswith("oid sha256:"):
            oid = line.split("sha256:", 1)[1].strip()
        elif line.startswith("size "):
            size = int(line.split(" ", 1)[1].strip())
    if oid and size is not None:
        return oid, size
    return None


def parse_bucket_list(raw_buckets: Optional[List[str]], include_all: bool) -> List[str]:
    if include_all:
        return list(ALL_BUCKETS)
    if not raw_buckets:
        env_b = os.environ.get("BUCKETS", "").strip()
        if env_b:
            return [x for x in re.split(r"[\s,]+", env_b) if x]
        return list(DEFAULT_BUCKETS)
    out: List[str] = []
    for item in raw_buckets:
        for tok in re.split(r"[\s,]+", item.strip()):
            if tok and tok not in out:
                out.append(tok)
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="下载并校验性能压测数据集（支持 ModelScope / 镜像 / 并发 LFS）")
    ap.add_argument(
        "--dataset-dir",
        default=str(PERF_DIR / "datasets_clean"),
        help="数据集目录（默认 thvv/perf/datasets_clean）",
    )
    ap.add_argument(
        "--buckets",
        nargs="*",
        default=None,
        help="要下载的档位（如 1k 9k 16k 或逗号分隔；默认 1k~512k 共 8 档）",
    )
    ap.add_argument("--all", action="store_true", help="包含 1m 超长档在内的全部 9 个档位")
    ap.add_argument("--repo", default="", help="GitHub 仓库（owner/repo 或完整 URL）")
    ap.add_argument(
        "--ms-repo",
        default=os.environ.get("DATASET_MS_REPO", "").strip(),
        help="ModelScope 数据集仓库（如 owner/yuanji-sla-benchmark-datasets，国内直连推荐）",
    )
    ap.add_argument(
        "--base-url",
        default=os.environ.get("DATASET_BASE_URL", "").strip(),
        help="可选自定义镜像基地址（直接下载 <base-url>/perf_zh_<bucket>.jsonl）",
    )
    ap.add_argument(
        "--workers",
        type=int,
        default=int(os.environ.get("DATASET_WORKERS", "4")),
        help="并发下载线程数（默认 4）",
    )
    ap.add_argument("--check-only", action="store_true", help="仅检查数据集就绪状态，不下载")
    ap.add_argument("--force", action="store_true", help="强制重新下载")
    ap.add_argument("--no-git-lfs", action="store_true", help="跳过 git-lfs，直接使用多线程 Python 下载")
    ap.add_argument("--prefer-git-lfs", action="store_true", help="在国内环境也优先尝试 git-lfs pull")
    args = ap.parse_args()

    dataset_dir = Path(args.dataset_dir)
    dataset_dir.mkdir(parents=True, exist_ok=True)
    buckets = parse_bucket_list(args.buckets, args.all)

    need_fetch: List[Tuple[str, Path, Optional[Tuple[str, int]]]] = []
    ready_cnt = 0
    for b in buckets:
        p = dataset_dir / f"perf_zh_{b}.jsonl"
        if not args.force and is_valid_dataset(p):
            sz_mb = p.stat().st_size / 1024 / 1024
            print(f"  ✓ perf_zh_{b}.jsonl 已就绪 ({sz_mb:.1f} MB)")
            ready_cnt += 1
            continue
        ptr = parse_lfs_pointer(p) or pointer_from_backup_dir(p) or pointer_from_git(p)
        status = "Git LFS 指针（未下载）" if ptr else "缺失"
        if args.check_only:
            size_hint = f"，预期 {ptr[1] / 1024 / 1024:.1f} MB" if ptr else ""
            print(f"  ✗ perf_zh_{b}.jsonl {status}{size_hint}")
        need_fetch.append((b, p, ptr))

    if args.check_only:
        return 0 if not need_fetch else 1

    if not need_fetch:
        print(f"[datasets] 全部 {ready_cnt} 个档位数据集已就绪。")
        return 0

    region, _ = detect_region()
    workers = max(1, min(args.workers, 8))

    # 策略 1：自定义镜像基地址直下（多线程并发）
    if args.base_url:
        base = args.base_url.rstrip("/")
        print(f"[datasets] 从自定义镜像并发下载 {len(need_fetch)} 个数据集 (workers={workers}) <- {base}", flush=True)

        def _dl_mirror(item: Tuple[str, Path, Optional[Tuple[str, int]]]) -> bool:
            b, p, ptr = item
            url = f"{base}/{p.name}"
            try:
                speed = download_file(
                    url,
                    p,
                    expected_size=ptr[1] if ptr else None,
                    expected_sha256=ptr[0] if ptr else None,
                )
                print(f"  ✓ {p.name} 下载完成 ({speed:.1f} MB/s)", flush=True)
                return True
            except Exception as exc:
                print(f"  ✗ {p.name} 下载失败: {exc}", file=sys.stderr)
                return False

        with concurrent.futures.ThreadPoolExecutor(max_workers=min(workers, len(need_fetch))) as pool:
            results = list(pool.map(_dl_mirror, need_fetch))
        return 0 if all(results) else 1

    # 策略 2：ModelScope 数据集源（若已配置 --ms-repo / DATASET_MS_REPO）
    if args.ms_repo:
        need_fetch = download_from_modelscope(args.ms_repo, need_fetch, workers=workers)
        if not need_fetch:
            print("[datasets] ✅ 全部数据集已通过 ModelScope 下载并校验完成！")
            return 0
        print(f"[datasets] ⚠ 仍有 {len(need_fetch)} 个档位未从 ModelScope 完成，回退 Git LFS...", file=sys.stderr)

    # 策略 3：海外环境（或显式 --prefer-git-lfs）且装有 git-lfs 时优先尝试 git lfs pull；
    # 国内环境默认跳过易卡死的 git-lfs，直接走多线程 Python LFS 客户端（支持国内代理回退）
    if not args.no_git_lfs and not args.force and (region != "cn" or args.prefer_git_lfs):
        pending_buckets = [b for b, _, _ in need_fetch]
        if try_git_lfs_pull(dataset_dir, pending_buckets):
            still_need = []
            for b, p, ptr in need_fetch:
                if is_valid_dataset(p):
                    print(f"  ✓ {p.name} 已通过 git-lfs 拉取 ({p.stat().st_size / 1024 / 1024:.1f} MB)")
                else:
                    still_need.append((b, p, ptr))
            need_fetch = still_need
            if not need_fetch:
                print("[datasets] 全部数据集已通过 git-lfs 下载完成。")
                return 0

    # 策略 4：内置多线程 Git LFS Batch API（国内自动带代理回退）
    repo_url = detect_repo_url(args.repo)
    lfs_targets = [(b, p, ptr) for b, p, ptr in need_fetch if ptr is not None]
    missing_ptrs = [b for b, _, ptr in need_fetch if ptr is None]
    for b in missing_ptrs:
        print(f"  ✗ perf_zh_{b}.jsonl 既不存在也无 LFS 指针信息，无法自动下载", file=sys.stderr)

    if not lfs_targets:
        return 1

    if region == "cn" and not args.ms_repo:
        print(
            "[datasets] 提示: 当前为国内网络，将使用多线程 Git LFS 下载（支持代理回退）；"
            "如需最高内网/国内速度，可设置 DATASET_MS_REPO=<ModelScope数据集> 或 DATASET_BASE_URL=<对象存储镜像>",
            flush=True,
        )

    print(
        f"[datasets] 使用内置多线程 Git LFS 客户端下载 {len(lfs_targets)} 个数据集 "
        f"(workers={workers}, region={region}, 仓库: {repo_url}) ...",
        flush=True,
    )
    batch_objs = [{"oid": ptr[0], "size": ptr[1]} for _, _, ptr in lfs_targets]
    resp_map = lfs_batch_https(repo_url, batch_objs, region=region)
    if not resp_map or not any("download" in o.get("actions", {}) for o in resp_map.values()):
        resp_map = lfs_batch_ssh(repo_url, batch_objs)

    if not resp_map:
        print(
            "[fail] 无法连接 Git LFS 服务。请检查网络，或设置 DATASET_MS_REPO / DATASET_BASE_URL 指定国内镜像。",
            file=sys.stderr,
        )
        return 1

    def _dl_lfs(item: Tuple[str, Path, Tuple[str, int]]) -> bool:
        b, p, ptr = item
        oid, size = ptr
        obj = resp_map.get(oid, {})
        dl = obj.get("actions", {}).get("download")
        if not dl:
            err = obj.get("error", {}).get("message", "对象在远端 LFS 存储中不存在")
            print(f"  ✗ {p.name} 无法获取下载链接: {err}", file=sys.stderr)
            return False

        raw_href = dl["href"]
        headers = dl.get("header", {})
        cand_urls = _build_github_proxy_urls(raw_href, region=region)
        print(f"  ↓ {p.name} ({size / 1024 / 1024:.1f} MB) ...", flush=True)
        last_err = ""
        for idx, cand_url in enumerate(cand_urls):
            # 仅对原始 href 传递签名的自定义 header，避免代理拒绝
            use_headers = headers if cand_url == raw_href else {}
            try:
                speed = download_file(
                    cand_url,
                    p,
                    headers=use_headers,
                    expected_size=size,
                    expected_sha256=oid,
                    retries=2 if idx == 0 else 1,
                )
                print(
                    f"  ✓ {p.name} 下载并校验完成 ({size / 1024 / 1024:.1f} MB, {speed:.1f} MB/s)",
                    flush=True,
                )
                return True
            except Exception as exc:
                last_err = str(exc)
        print(f"  ✗ {p.name} 下载失败: {last_err}", file=sys.stderr)
        return False

    with concurrent.futures.ThreadPoolExecutor(max_workers=min(workers, len(lfs_targets))) as pool:
        ok_list = list(pool.map(_dl_lfs, lfs_targets))

    failed = len(missing_ptrs) + sum(1 for ok in ok_list if not ok)
    if failed == 0:
        print("[datasets] ✅ 全部请求档位数据集已就绪！")
        return 0
    print(f"[datasets] ⚠ 有 {failed} 个档位下载失败。", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
