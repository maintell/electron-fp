#!/usr/bin/env python3
"""对比（并可同步）本 fork 的 patches/ 与上游 electron 指定提交的 patches/。

背景：本 fork 的 `patches/` 是上游对应版本的副本（已核对：与 DEPS 指向的
Chromium 版本逐字节一致，258/258 哈希相同）。因此升级 Chromium 时**不需要
重新导出 patch**，只需要把上游 bump 提交里的 `patches/` 同步过来。

用法：
    python3 script/sync-upstream-patches.py <upstream-commit-or-tag>
    python3 script/sync-upstream-patches.py <upstream-commit-or-tag> --apply
    python3 script/sync-upstream-patches.py <ref> --upstream-repo /path/to/electron-clone

示例（升级到 chromium 154.0.8023.0 的那次 bump）：
    python3 script/sync-upstream-patches.py 30c7c64f5
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile


def git(*args: str, cwd: str | None = None, text: bool = True):
    return subprocess.run(
        ["git", *args], cwd=cwd, check=True,
        capture_output=text, text=text,
    ).stdout


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("ref", help="上游提交或 tag")
    parser.add_argument("--apply", action="store_true", help="用上游内容覆盖有差异的文件")
    parser.add_argument("--upstream-repo", help="复用已有的 electron clone（避免重新 clone）")
    args = parser.parse_args()

    repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    tmp = None
    try:
        if args.upstream_repo and os.path.isdir(os.path.join(args.upstream_repo, ".git")):
            up = args.upstream_repo
            print(f"==> 复用上游仓库 {up}")
        else:
            tmp = tempfile.mkdtemp()
            up = os.path.join(tmp, "up")
            print("==> 克隆上游 electron（blobless）")
            git("clone", "--quiet", "--filter=blob:none", "--no-checkout",
                "https://github.com/electron/electron", up)
            print(f"==> 拉取 {args.ref}")
            git("-C", up, "fetch", "--quiet", "--depth", "1", "origin", args.ref)

        commit = git("-C", up, "rev-parse", f"{args.ref}^{{commit}}").strip()
        print(f"    commit = {commit}")

        # 上游 patches/ 的路径与 blob 哈希（一次 ls-tree 拿全）
        listing = git("-C", up, "ls-tree", "-r", commit, "patches/")
        upstream: dict[str, str] = {}
        for line in listing.splitlines():
            meta, path = line.split("\t", 1)
            parts = meta.split()
            if len(parts) == 3 and path.endswith(".patch"):
                upstream[path] = parts[2]
        print(f"    上游 patch 数 = {len(upstream)}")

        # 本地哈希：一次 git hash-object --stdin-paths
        local_paths = sorted(
            os.path.relpath(os.path.join(dp, f), repo_root).replace(os.sep, "/")
            for dp, _, fs in os.walk(os.path.join(repo_root, "patches"))
            for f in fs if f.endswith(".patch")
        )
        local_hash: dict[str, str] = {}
        if local_paths:
            out = subprocess.run(
                ["git", "hash-object", "--stdin-paths"],
                cwd=repo_root, input="\n".join(local_paths),
                capture_output=True, text=True, check=True,
            ).stdout.split()
            local_hash = dict(zip(local_paths, out))

        same, diff, only_up, only_local = 0, [], [], []
        for path, up_hash in sorted(upstream.items()):
            if path not in local_hash:
                only_up.append(path)
            elif local_hash[path] == up_hash:
                same += 1
            else:
                diff.append(path)
        for path in local_hash:
            if path not in upstream:
                only_local.append(path)

        for path in diff:
            print(f"DIFF           {path}")
        for path in only_up:
            print(f"ONLY-UPSTREAM  {path}")
        for path in only_local:
            print(f"ONLY-LOCAL     {path}")

        print(f"\n==> 汇总: same={same} diff={len(diff)} "
              f"only_upstream={len(only_up)} only_local={len(only_local)}")

        if args.apply and diff:
            print(f"==> 覆盖 {len(diff)} 个文件")
            for path in diff:
                content = git("-C", up, "show", f"{commit}:{path}", text=False)
                with open(os.path.join(repo_root, path), "wb") as f:
                    f.write(content)
                print(f"    updated {path}")
            print("\n完成，请检查 git diff 后提交。")
        elif diff:
            print(f"\n存在差异；确认后加 --apply 覆盖。")
        return 0
    finally:
        if tmp:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())