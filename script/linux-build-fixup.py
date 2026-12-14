#!/usr/bin/env python3
"""Linux 构建修复脚本（archive 方式重建源码树时使用）。

背景：当 Chromium/Node/V8 源码是用 `+archive/<sha>.tar.gz` 手工下载、而不是
正规 `gclient sync` 取得时，会缺失 gclient hooks 生成的文件、patch 部分应用
残留冲突标记、以及部分 patch 未覆盖 BUILD.gn。本脚本把这些补丁集中处理，
且**幂等** —— 重复运行不会产生副作用。

用法（在任意目录）：

    python3 src/electron/script/linux-build-fixup.py            # 自动推断 src 根
    python3 src/electron/script/linux-build-fixup.py --src /root/eb3/src

前提：electron 已 checkout 到与 Chromium 版本配套的提交（本仓库对应
Chromium 154.0.8015.0 时用 c3a1e5c4b7），否则 patch 版本对不上。
"""

from __future__ import annotations

import argparse
import os
import re
import sys

ZERO_HASH = "0" * 40

# 冲突标记（兼容 CRLF）
CONFLICT_RE = re.compile(
    r"<<<<<<< [^\n]*\r?\n(.*?)=======\r?\n.*?>>>>>>> [^\n]*\r?\n", re.S
)


def log(action: str, target: str) -> None:
    print(f"[{action}] {target}")


def ensure_file(path: str, content: str) -> None:
    """文件不存在才创建（生成头文件，内容用零哈希占位）。"""
    if os.path.exists(path):
        return
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(content)
    log("created", path)


def replace_once(path: str, old: str, new: str, label: str) -> None:
    """做一次精确替换；已替换过则跳过，找不到则告警。"""
    if not os.path.exists(path):
        log("MISS-FILE", path)
        return
    with open(path, encoding="utf-8", newline="") as f:
        s = f.read()
    if new in s:
        log("skip", label)
        return
    if old not in s:
        log("MISS-PATTERN", label)
        return
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(s.replace(old, new, 1))
    log("patched", label)


def strip_conflict_markers(root: str, exts: tuple[str, ...]) -> int:
    """清理 patch 三方合并失败留下的冲突标记，保留 ours 一侧。

    只扫描 patch 可能触及的目录，避免遍历整棵 30G+ 源码树。
    """
    scan_dirs = (
        "build", "chrome", "components", "content", "crypto", "electron",
        "extensions", "gpu", "net", "services", "ui", "v8",
        "third_party/electron_node", "third_party/boringssl",
        "third_party/devtools-frontend", "third_party/ffmpeg",
        "third_party/sqlite", "third_party/webrtc", "third_party/perfetto",
        "third_party/nan", "third_party/libaddressinput",
        "third_party/squirrel.mac", "third_party/engflow-reclient-configs",
    )
    n = 0
    for rel in scan_dirs:
        base = os.path.join(root, rel)
        if not os.path.isdir(base):
            continue
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = [d for d in dirnames if d not in (".git", "out", "node_modules")]
            for name in filenames:
                if not name.endswith(exts):
                    continue
                path = os.path.join(dirpath, name)
                try:
                    with open(path, encoding="utf-8", errors="ignore", newline="") as f:
                        s = f.read()
                except OSError:
                    continue
                if "<<<<<<<" not in s:
                    continue
                s2 = CONFLICT_RE.sub(r"\1", s)
                if s2 != s:
                    with open(path, "w", encoding="utf-8", errors="ignore", newline="") as f:
                        f.write(s2)
                    log("dedup-conflict", path)
                    n += 1
    return n


def dedup_adjacent_blocks(path: str, max_block: int = 12) -> int:
    """删除"完全相同且相邻"的重复块（冲突标记清理的典型副作用）。"""
    if not os.path.exists(path):
        return 0
    with open(path, encoding="utf-8", newline="") as f:
        lines = f.read().splitlines(keepends=True)
    removed, i = 0, 0
    while i < len(lines):
        hit = False
        for size in range(max_block, 2, -1):
            a, b = lines[i:i + size], lines[i + size:i + 2 * size]
            if len(a) == size and a == b and any(x.strip() for x in a):
                del lines[i + size:i + 2 * size]
                removed += 1
                hit = True
                break
        if not hit:
            i += 1
    if removed:
        with open(path, "w", encoding="utf-8", newline="") as f:
            f.write("".join(lines))
        log("dedup-block", f"{path} (-{removed})")
    return removed


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--src", help="Chromium src 根目录（含 electron/ 子目录）")
    args = parser.parse_args()

    here = os.path.dirname(os.path.abspath(__file__))          # src/electron/script
    src = os.path.abspath(args.src) if args.src else os.path.abspath(
        os.path.join(here, "..", "..")                          # -> src
    )
    if not os.path.isdir(os.path.join(src, "electron")):
        print(f"src 根目录不正确：{src}（应包含 electron/ 子目录）", file=sys.stderr)
        return 2
    log("src-root", src)

    # 1) gclient hooks 会生成、archive 方式缺失的版本头
    ensure_file(os.path.join(src, "gpu/webgpu/dawn_commit_hash.h"),
                f'#define DAWN_COMMIT_HASH "{ZERO_HASH}"\n')
    ensure_file(os.path.join(src, "skia/ext/skia_commit_hash.h"),
                f'#define SKIA_COMMIT_HASH "{ZERO_HASH}"\n')
    ensure_file(os.path.join(src, "gpu/config/gpu_lists_version.h"),
                f'#define GPU_LISTS_VERSION "{ZERO_HASH}"\n')
    # DAWN_VERSION 必须是 40 字符哈希或空串，否则生成器断言失败
    ensure_file(os.path.join(src, "gpu/webgpu/DAWN_VERSION"), "")

    # 2) 让 gn 允许 electron / electron_node 使用 exec_script
    replace_once(
        os.path.join(src, "build/dotfile_settings.gni"),
        '    "//build/config/win/visual_studio_version.gni",',
        '    "//build/config/win/visual_studio_version.gni",\n'
        '    "//electron/BUILD.gn",\n'
        '    "//third_party/electron_node/node.gni",',
        "exec_script_allowlist",
    )

    # 3) clang 版本断言放宽（-2 与 -3 属同一 LLVM 提交，编译兼容）
    replace_once(
        os.path.join(src, "build/config/compiler/BUILD.gn"),
        '                             _expected_clang_revision,\n'
        '                             "$_expected_clang_revision,*",',
        '                             "llvmorg-24-init-3796-g20e97c4b*",',
        "clang-assert",
    )

    # 4) electron_node 的 gn 文件
    node_gni = os.path.join(src, "third_party/electron_node/node.gni")
    replace_once(
        node_gni,
        'node_module_version = exec_script("$node_path/tools/getmoduleversion.py", [], "value")',
        "node_module_version = 150",
        "node_module_version",
    )
    dedup_adjacent_blocks(node_gni)
    dedup_adjacent_blocks(os.path.join(src, "third_party/electron_node/unofficial.gni"))
    dedup_adjacent_blocks(os.path.join(src, "third_party/electron_node/tools/js2c.cc"))

    # 5) process_singleton.h 可能多出一个 #endif（冲突清理残留）
    ps_h = os.path.join(src, "chrome/browser/process_singleton.h")
    if os.path.exists(ps_h):
        with open(ps_h, encoding="utf-8", newline="") as f:
            lines = f.read().splitlines(keepends=True)
        n_if = sum(1 for l in lines if l.lstrip().startswith("#if"))
        n_end = sum(1 for l in lines if l.lstrip().startswith("#endif"))
        if n_end == n_if + 1:
            for i, l in enumerate(lines):
                if l.strip() == "#endif" and i > 10:
                    del lines[i]
                    with open(ps_h, "w", encoding="utf-8", newline="") as f:
                        f.write("".join(lines))
                    log("removed-stray-endif", ps_h)
                    break

    # 6) process_singleton_dialog_linux.cc 未被任何 target 编译
    replace_once(
        os.path.join(src, "chrome/browser/BUILD.gn"),
        '    sources = [ "process_singleton_posix.cc" ]',
        '    sources = [\n'
        '      "process_singleton_posix.cc",\n'
        '      "ui/dialogs/process_singleton_dialog_linux.cc",\n'
        "    ]",
        "process_singleton sources",
    )

    # 7) SubtlePassKey 私有构造（Electron patch 未覆盖时改用公开工厂）
    replace_once(
        os.path.join(src, "components/os_crypt/sync/os_crypt_linux.cc"),
        "  return crypto::SubtlePassKey{};",
        "  return crypto::SubtlePassKey::ForTesting();",
        "SubtlePassKey",
    )

    # 8) 系统 at-spi 已定义 ATSPI_CHECK_VERSION，避免宏重定义
    replace_once(
        os.path.join(src, "ui/accessibility/platform/inspect/ax_inspect_utils_auralinux.cc"),
        "#define ATSPI_CHECK_VERSION(major, minor, micro)",
        "#ifndef ATSPI_CHECK_VERSION\n#define ATSPI_CHECK_VERSION(major, minor, micro)",
        "atspi-macro-guard",
    )
    replace_once(
        os.path.join(src, "ui/accessibility/platform/inspect/ax_inspect_utils_auralinux.cc"),
        "       (micro) <= ATSPI_MICRO_VERSION)\n",
        "       (micro) <= ATSPI_MICRO_VERSION)\n#endif  // ATSPI_CHECK_VERSION\n",
        "atspi-macro-endguard",
    )

    # 9) c-ares 在新 clang 下的 const 限定符告警（-Werror）
    replace_once(
        os.path.join(src, "third_party/electron_node/deps/cares/src/lib/str/ares_str.c"),
        "    ptr = memchr(big, little[0], big_len);",
        "    ptr = (unsigned char*)memchr(big, little[0], big_len);",
        "cares-const-cast",
    )

    # 10) 兜底：清理残留冲突标记
    n = strip_conflict_markers(
        src, (".gn", ".gni", ".py", ".h", ".cc", ".c", ".mm", ".js", ".mojom")
    )
    log("conflict-scan", f"fixed {n} file(s)")

    print("\n完成。下一步：")
    print("  gn gen out/Testing --args='import(\"//electron/build/args/testing.gn\") "
          "target_cpu=\"x64\" use_sysroot=false is_debug=false symbol_level=0'")
    print("  ninja -C out/Testing electron -j 8   # 15GB 内存机器不要超过 -j8")
    return 0


if __name__ == "__main__":
    sys.exit(main())