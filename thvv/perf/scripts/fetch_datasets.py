#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""下载并校验性能压测数据集（支持无 git-lfs 环境的海外/国内机器）。

工作方式：
1. 扫描 datasets_clean/perf_zh_<bucket>.jsonl，自动识别哪些仍是 Git LFS 指针文件。
2. 如已安装 git-lfs 且位于 git 仓库中，优先尝试 `git lfs pull --include=...`。
3. 如未安装 git-lfs 或拉取失败，自动降级为纯 Python Git LFS Batch API 下载：
   - 公开 GitHub 仓库直接走 HTTPS（无需 SSH Key、无需 git-lfs，海外机器开箱即用）；
   - 私有仓库自动尝试 SSH `git-lfs-authenticate`；
   - 支持 `--base-url` / `DATASET_BASE_URL` 指定自定义镜像地址。
4. 下载完成后逐文件校验字节大小与 SHA256，原子替换指针文件。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Dict, List, Optional, Tuple

SCRIPT_DIR = Path(__file__).resolve().parent
PERF_DIR = SCRIPT_DIR.parent
REPO_ROOT = PERF_DIR.parent.parent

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


def lfs_batch_https(repo_url: str, objects: List[Dict[str, object]]) -> Optional[Dict[str, dict]]:
    """通过公开 HTTPS Git LFS Batch API 获取下载链接（无需鉴权）。"""
    owner_repo = parse_github_owner_repo(repo_url)
    if owner_repo:
        owner, repo = owner_repo
        batch_url = f"https://github.com/{owner}/{repo}.git/info/lfs/objects/batch"
    else:
        base = repo_url.rstrip("/")
        if not base.endswith(".git"):
            base += ".git"
        batch_url = f"{base}/info/lfs/objects/batch"

    body = json.dumps({
        "operation": "download",
        "transfers": ["basic"],
        "objects": objects,
    }).encode("utf-8")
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
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return {o["oid"]: o for o in data.get("objects", [])}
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
        raw = subprocess.check_output(cmd, text=True, stderr=subprocess.PIPE, timeout=30)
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
        with urllib.request.urlopen(req, timeout=30) as resp:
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
) -> None:
    tmp_path = dest.with_suffix(dest.suffix + ".tmp")
    req_headers = {"User-Agent": "yuanji-sla-benchmark/fetch_datasets"}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, headers=req_headers)
    h = hashlib.sha256()
    downloaded = 0
    last_pct = -1
    try:
        with urllib.request.urlopen(req, timeout=300) as resp, open(tmp_path, "wb") as out:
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
                    if pct >= last_pct + 20 or pct == 100:
                        print(
                            f"    ... {dest.name}: {downloaded / 1024 / 1024:.1f} / "
                            f"{total / 1024 / 1024:.1f} MB ({pct}%)",
                            flush=True,
                        )
                        last_pct = pct
        if expected_size is not None and downloaded != expected_size:
            raise RuntimeError(f"文件大小不匹配: 实得 {downloaded}, 预期 {expected_size}")
        if expected_sha256 is not None and h.hexdigest() != expected_sha256:
            raise RuntimeError(f"SHA256 校验失败: 实得 {h.hexdigest()}, 预期 {expected_sha256}")
        os.replace(tmp_path, dest)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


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
    ap = argparse.ArgumentParser(description="下载并校验性能压测数据集（自动处理 Git LFS）")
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
        "--base-url",
        default=os.environ.get("DATASET_BASE_URL", ""),
        help="可选自定义镜像基地址（直接下载 <base-url>/perf_zh_<bucket>.jsonl）",
    )
    ap.add_argument("--check-only", action="store_true", help="仅检查数据集就绪状态，不下载")
    ap.add_argument("--force", action="store_true", help="强制重新下载")
    ap.add_argument("--no-git-lfs", action="store_true", help="跳过 git-lfs，直接使用纯 Python 下载")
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

    # 策略 1：自定义镜像直下
    if args.base_url:
        base = args.base_url.rstrip("/")
        failed = 0
        for b, p, ptr in need_fetch:
            url = f"{base}/{p.name}"
            print(f"[datasets] 从镜像下载 {p.name} <- {url}", flush=True)
            try:
                download_file(
                    url,
                    p,
                    expected_size=ptr[1] if ptr else None,
                    expected_sha256=ptr[0] if ptr else None,
                )
                print(f"  ✓ {p.name} 下载完成", flush=True)
            except Exception as exc:
                print(f"  ✗ {p.name} 下载失败: {exc}", file=sys.stderr)
                failed += 1
        return 0 if failed == 0 else 1

    # 策略 2：若本机已安装 git-lfs，优先尝试 git lfs pull
    if not args.no_git_lfs and not args.force:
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

    # 策略 3：纯 Python Git LFS Batch API（无需安装 git-lfs）
    repo_url = detect_repo_url(args.repo)
    lfs_targets = [(b, p, ptr) for b, p, ptr in need_fetch if ptr is not None]
    missing_ptrs = [b for b, _, ptr in need_fetch if ptr is None]
    for b in missing_ptrs:
        print(f"  ✗ perf_zh_{b}.jsonl 既不存在也无 LFS 指针信息，无法自动下载", file=sys.stderr)

    if not lfs_targets:
        return 1

    print(
        f"[datasets] 使用内置 Git LFS 客户端下载 {len(lfs_targets)} 个数据集 "
        f"(仓库: {repo_url}) ...",
        flush=True,
    )
    batch_objs = [{"oid": ptr[0], "size": ptr[1]} for _, _, ptr in lfs_targets]
    resp_map = lfs_batch_https(repo_url, batch_objs)
    if not resp_map or not any("download" in o.get("actions", {}) for o in resp_map.values()):
        resp_map = lfs_batch_ssh(repo_url, batch_objs)

    if not resp_map:
        print(
            "[fail] 无法连接 Git LFS 服务。请检查网络，或通过 DATASET_BASE_URL 指定镜像地址。",
            file=sys.stderr,
        )
        return 1

    failed = len(missing_ptrs)
    for b, p, ptr in lfs_targets:
        oid, size = ptr
        obj = resp_map.get(oid, {})
        dl = obj.get("actions", {}).get("download")
        if not dl:
            err = obj.get("error", {}).get("message", "对象在远端 LFS 存储中不存在")
            print(f"  ✗ {p.name} 无法获取下载链接: {err}", file=sys.stderr)
            failed += 1
            continue
        print(f"  ↓ {p.name} ({size / 1024 / 1024:.1f} MB) ...", flush=True)
        try:
            download_file(
                dl["href"],
                p,
                headers=dl.get("header", {}),
                expected_size=size,
                expected_sha256=oid,
            )
            print(f"  ✓ {p.name} 下载并校验完成 ({size / 1024 / 1024:.1f} MB)", flush=True)
        except Exception as exc:
            print(f"  ✗ {p.name} 下载失败: {exc}", file=sys.stderr)
            failed += 1

    if failed == 0:
        print("[datasets] ✅ 全部请求档位数据集已就绪！")
        return 0
    print(f"[datasets] ⚠ 有 {failed} 个档位下载失败。", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
