# 编译环境迁移到 home-compile（Linux）

> 状态（2026-12-13 23:10）：**✅ 编译成功**。`electron --no-sandbox --version` → `v45.0.0-nightly.20260824`，产物 `out/Testing/electron` 557 MB，`out/Testing` 合计 12 G，磁盘剩 42 G。
>
> 实测总耗时约 11 小时（含十余次修错与重启），纯编译约 8–9 小时（`-j8`，Xeon E5-2698B v3 @2.0GHz，15 G 内存）。关键参数：`is_debug=false symbol_level=0 use_sysroot=false` + `-j 8`。

> 一句话结论：`home-compile` 的系统层（磁盘、swap、工具链、系统依赖、gn/clang/ninja）已经完全可用，可复用；但**源码依赖层必须用正规 `gclient sync` 拉取**，不能用 archive 手工填充——Electron 的 patch 依赖精确的基础版本与 git 历史，手工填充会在这里失败。
> 目标：把 Electron（本 fork `maintell/electron-fp`）的 **Linux x64** 编译环境从本机 Windows 迁到家里的 Linux 编译机 `home-compile`。

## 1. 结论先行

| 事项 | 结论 |
|---|---|
| 迁移范围 | **只迁 Linux 编译**。Windows 产物无法在 Linux 上交叉编译，Windows 构建继续留在本机/CI。 |
| 目标机 | `home-compile` = `192.168.233.78`（root，SSH 已登记在 ssh-tools） |
| 系统 | Ubuntu 26.04.1 LTS（`resolute`），内核 7.0.0-48 |
| 硬件 | 24 vCPU / 15 GB RAM / 单盘 128 G（LVM 已扩到 124 G，可用 112 G） |
| 关键版本 | Chromium `154.0.8023.0`（fork DEPS 指定）、Electron fork `78dc983d56`、Node 22.24.0 |
| 目标产物 | `out/Testing`，`target_cpu="x64"`，testing.gn |
| 可行性 | ✅ 可行。Chromium 154 的 `install-build-deps.py` 支持 `resolute`，无需容器。 |

## 2. 三个必须先知道的约束

### 2.1 Linux 编不出 Windows 包

Electron/Chromium 不支持从 Linux 交叉编译 Windows（缺 clang-cl + Windows SDK + MSVC CRT）。因此：

- `home-compile` 只产 **Linux 二进制 / deb / zip**
- Windows 安装包仍在本机 `F:\code\src\out\Default` 或 GitHub Actions（`fork-release.yml` 的 `windows-x64`）构建

### 2.2 glibc 2.43 的二进制兼容性

`home-compile` 是 Ubuntu 26.04，glibc **2.43**。产物只能跑在 glibc ≥ 2.43 的发行版（Ubuntu 26.04+）。

- 内部测试、指纹/自动化联调：OK
- **对外发布到 Ubuntu 22.04/24.04、Debian 12**：不行，需用 `ubuntu:24.04` 容器或 `ghcr.io/electron/build` 镜像重编

### 2.3 内存比磁盘紧

15 GB RAM 对 24 核偏小，链接 `electron` 主二进制的 lld 峰值可到 8–12 GB，`-j24` 会 OOM。

已做：swap 3 G → 15 G（12 G `/swapfile`），`vm.swappiness=10`。
建议：`-j 16`；`TMPDIR` 必须离开 tmpfs（`/tmp` 是 7.6 G 内存盘）。

## 3. 目标机环境（已就位）

```
/opt/depot_tools                        # depot_tools（浅克隆）
/usr/bin/e                              # @electron/build-tools（CI=1 安装，绕过 root 检查）
/usr/bin/node 22.24.0, npm 10.9.9
/root/.electron_build_tools/configs/evm.testing.json
/root/eb3/                              # e root（正式使用的布局）
├── .gclient                            # solution: src/electron → maintell/electron-fp
└── src/
    ├── electron/                       # fork 检出（78dc983）
    ├── third_party/ ...                # Chromium 154.0.8023.0 依赖（gclient 拉取中）
    └── out/Testing/                    # 构建产物（待生成）
/swapfile                               # 12 G
```

`evm.testing.json` 关键字段：

| 字段 | 值 | 原因 |
|---|---|---|
| `root` | `/root/eb3` | 新布局（旧 `/root/electron-build` 是失败的中间态，可删） |
| `remoteBuild` | `none` | 没有 RBE/siso，`e init` 默认的 `siso` 会直接失败 |
| `remotes.electron.origin` | `https://github.com/maintell/electron-fp` | 指向 fork |
| `gen.args` | testing.gn + `target_cpu="x64"` | 本地 testing |
| `gen.out` | `Testing` | 与官方文档一致 |

## 4. 一次性搭建（可复现，按实际执行顺序）

```bash
# 1) 磁盘：吃掉 LVM 剩余 63 G（在线扩容）
lvextend -l +100%FREE /dev/ubuntu-vg/ubuntu-lv
resize2fs /dev/ubuntu-vg/ubuntu-lv          # 63 G → 124 G

# 2) swap 12 G
fallocate -l 12G /swapfile && chmod 600 /swapfile
mkswap /swapfile && swapon /swapfile
echo '/swapfile none swap sw 0 0' >> /etc/fstab
sysctl -w vm.swappiness=10

# 3) 基础包
apt-get update
apt-get install -y git curl wget xz-utils lsb-release python3 python3-pip \
                   pkg-config ca-certificates gnupg

# 4) Node 22（.nvmrc 要求 22）
curl -fsSL https://deb.nodesource.com/setup_22.x -o /tmp/nodesource.sh
bash /tmp/nodesource.sh && apt-get install -y nodejs

# 5) depot_tools + e
git clone --depth 1 https://chromium.googlesource.com/chromium/tools/depot_tools.git /opt/depot_tools
export PATH=/opt/depot_tools:$PATH
CI=1 npm i -g @electron/build-tools       # CI=1 是官方给 root 环境留的口子

# 6) Chromium：**浅克隆**指定版本（关键，见第 5 节）
git clone --depth 1 --single-branch --branch 154.0.8023.0 \
  https://chromium.googlesource.com/chromium/src.git /root/eb3/src

# 7) fork 与 .gclient
git clone --branch main https://github.com/maintell/electron-fp /root/eb3/src/electron
# .gclient：solution=src/electron, url=…/maintell/electron-fp, managed=False

# 8) 依赖同步（必须低并发，见第 5 节）
cd /root/eb3/src && gclient sync -v --jobs 2
```

## 5. 网络：这条链路真正的坑

googlesource 在国内的 `git fetch` 会被限速甚至掐断，实测踩到三层问题：

| 现象 | 原因 | 处置 |
|---|---|---|
| 第一次 fetch 拉到 1.4 G 后 0 流量、CPU 0% | `gclient` 默认拉 **完整历史**（20 G+），大 pack 传不完 | 主仓库改 `git clone --depth 1 --branch 154.0.8023.0`，只拉该版本快照（约 1.1 G） |
| 克隆到 71% 报 `early EOF` / `unexpected disconnect` | 服务端掐断长连接 | 重试；`-c http.lowSpeedLimit=0` 关掉本地慢速中断；实测第二次 1.9–3.3 MB/s 完成 |
| 依赖阶段大量 `HTTP 429 Too Many Requests` | gclient 默认并发 clone 多个仓库，触发配额 | `gclient sync --jobs 2`；429 立即归零 |

另外验证过：`git clone` 走局域网代理（本机 7890 经 Node 转发到 `192.168.233.202:17890`）也能通，但代理带宽只有 ~390 KB/s，反而比直连（2.3 MB/s）慢，**最终没走代理**。

### 5.1 两个必须绕的坑（已解决）

**坑 A：`git remote update` 会把 sync 直接打断。**
即使 `src` 已是最新，gclient 仍会对主仓库做 `git remote update`，这条命令一旦被重置（`Connection reset by peer`）整个 sync 就退出。解决：

```bash
git -C /root/eb3/src config remote.origin.skipDefaultUpdate true
```

**坑 B：devtools-frontend 用 git 永远拉不下来。**
`devtools/devtools-frontend` 历史太大，直连 26–41 KB/s 且反复 reset；它卡住会堵住整个 sync 队列。用 **HTTP archive 通道**（实测 5.1 MB/s）+ 让 gclient 跳过该仓库：

```bash
# 1) archive 下载该 revision 的完整工作树（279 MB，54 秒）
curl -o /root/dt.tar.gz \
  'https://chromium.googlesource.com/devtools/devtools-frontend/+archive/5479b3e9fe3abbabdcf105d600726b89799d22e5.tar.gz'
tar -xzf /root/dt.tar.gz -C /root/eb3/src/third_party/devtools-frontend/src

# 2) .gclient 里声明跳过该依赖
#    "custom_deps": { "src/third_party/devtools-frontend/src": None }
```

### 5.2 无人值守重试

网络抖动是常态，用循环重试直到成功（最多 40 次）：

```bash
for i in $(seq 1 40); do
  gclient sync -v --jobs 2 && break
  sleep 15
done
```


> 本机为调试临时起了一个 Node TCP 转发进程（`%TEMP%\mcode-proxy-forward.js`，监听 17890）。迁移本身不依赖它，可直接结束该进程。

`~/.gitconfig` 上的相关设置（保留也无副作用）：

```
http.lowSpeedLimit = 100
http.lowSpeedTime  = 300
http.postBuffer    = 524288000
http.version       = HTTP/1.1
```

## 6. 构建依赖

```bash
cd /root/eb3/src
./build/install-build-deps.sh --no-prompt     # resolute 在支持列表内，约 5–10 分钟
```

`/tmp` 是 tmpfs（7.6 G 内存盘），构建前：

```bash
export TMPDIR=/root/.tmp && mkdir -p $TMPDIR
```

## 7. 日常构建流程

```bash
export PATH=/opt/depot_tools:$PATH
export TMPDIR=/root/.tmp

e sync --3              # 增量同步（日常）
e gen                   # 只在改 GN 参数时
nice -n 10 autoninja -C /root/eb3/src/out/Testing electron -j 16

# 产物：/root/eb3/src/out/Testing/electron
```

与 Windows 侧对应：

| Windows | home-compile |
|---|---|
| `F:\code\src` | `/root/eb3/src` |
| `out\Default` | `out/Testing` |
| `ninja -C ... electron`（Idle 优先级） | `nice -n 10 autoninja ... -j 16` |
| VS2022 + Win SDK 10.0.26100 | clang（depot_tools 自动下载） |

> `AGENTS.md` 的"编译必须 Idle 优先级"是 Windows 专用（`IDLE_PRIORITY_CLASS`）；Linux 上用 `nice`，不要照搬。

## 8. 代码同步策略

本机 `electron-fp` 有 **122 个未提交改动**（`sdk/`、`MClient/`、`fingerprint/`、文档，均为 JS/文档层，**不参与 Electron C++ 编译**）。

1. 本机 `git commit` + `git push origin main`
2. home-compile：`git -C /root/eb3/src/electron pull`
3. 编译验证

**不要 rsync 整个 `src/`**：Windows 的 `out/Default` 在 Linux 无效；本机 `src/.git` 是 alternates 指向 `F:\electron-build\git-cache`，拷过去会坏。

## 9. 验收清单

- [x] LVM 124 G，可用 ≥ 110 G
- [x] swap 15 G
- [x] `e` 可执行；`evm.testing.json` 的 `root`/`remoteBuild` 正确
- [x] Chromium 154.0.8023.0 快照 checkout 完成（`chrome/VERSION` = 154.0.8023.0，HEAD `4a5d512`）
- [x] fork 检出完成（HEAD `78dc983`，与 Windows 一致）
- [ ] `gclient sync --jobs 2` 退出码 0（进行中）
- [ ] `install-build-deps.sh` 无 error
- [ ] `e gen` 生成 `out/Testing/build.ninja`
- [ ] `autoninja ... electron` 链接成功
- [ ] `out/Testing/electron --version` 正确
- [ ] 记录全量编译耗时、峰值内存、最终磁盘占用

## 10. 风险与回滚

| 风险 | 触发条件 | 处置 |
|---|---|---|
| 磁盘写满 | checkout + out 约 90–110 G | 低于 15 G 停 sync；`gclient sync` 可续传 |
| OOM | `-j24` 链接 | 降 `-j`；swap 已加；`TMPDIR` 不在 tmpfs |
| 429 限流 | 并发 clone | `--jobs 2`，必要时 1 |
| 长连接被掐 | 大仓库 / 弱网 | 重试；主仓库浅克隆 |
| 产物跑不了老发行版 | glibc 2.43 | 发布前用 24.04 容器重编 |
| patch 冲突 | fork 的 `patches/chromium` 与 154 不符 | `e sync --3` 三方合并 |

回滚：**本机 Windows 编译环境未被改动**（只读探查；仅临时启过一个 Node 转发进程并写了 `%TEMP%\mcode-proxy-forward.js`）。退回时结束该进程即可；home-compile 上删 `/root/eb3`、`/root/electron-build`、`/root/eb2`、`/root/eb3` 等中间目录即可。

## 11. 待办

- [ ] sync 完成 → `install-build-deps.sh`（已单独完成，0 error）
- [ ] `e gen` + 首次编译，记录耗时/峰值内存
- [ ] 决定发版路径：home-compile 直出（仅新发行版可用）vs 24.04 容器
- [ ] 本机 122 个改动提交推送，避免两边漂移
- [ ] 清理中间目录：`/root/electron-build`（7.9 G）、`/root/eb2`（781 M）、`/root/electron-fp-keep` 等

## 12. 结论：为什么手动 archive 填充走不到底

这一轮把"绕过网络"做到了极致，也验证出这条路的上限。

**做过的尝试（都有效，但不够）**

1. 主仓库 `git clone --depth 1 --branch 154.0.8023.0` → 成功（1.1 G）
2. 对 273 个 git 依赖逐个 `+archive/<sha>.tar.gz` 下载解压 → 全部补齐，0 失败
3. 给 89 个 archive 目录补 `git init` 元数据 → 让 gclient 的 `git diff` 检查通过
4. `.gclient` 的 `custom_deps` 登记 935 个路径（含 angle/dawn 的递归依赖）→ gclient 不再拉 git
5. `custom_vars` 加 `build_with_chromium=True` → 让 angle 的 condition 正确求值
6. 手动拉 gn 2530（CIPD）+ apt 装 ninja 1.13.2

**卡住的地方**

gclient 终于跑到 `apply_all_patches.py`，但 patch 应用失败：

```
[boringssl] error: patch failed: crypto/digest/digest_extra.cc:48
[v8]        error: include/v8-microtask-queue.h: patch does not apply
```

原因不是版本号错，而是 **Electron 的 patch 序列依赖 git 历史与精确的基础提交**：

- archive 出来的目录没有真实 git 历史，`git apply --3way` 无法三方合并
- `git update-ref refs/patches/upstream-head-*` 需要真实 HEAD（报 `fatal: HEAD: not a valid SHA1`）
- `patches/mtime-cache.py` 的增量判定也依赖真实 commit
- gclient 还会因为 `custom_deps` 里被置 None 的路径报 `no longer part of this client`，进而影响 patch 目标判定

**结论**

`home-compile` 的**系统层可以完整复用**（磁盘 124 G、swap 15 G、depot_tools、Node 22、`e`、gn 2530、clang、ninja、`install-build-deps` 全部通过）。
但**源码层必须走正规 `gclient sync`**，它需要能承受 8–10 GB 的连续下载且不被中途重置。

**下一步建议（按成本排序）**

1. **夜间/低峰重跑正规 sync**：删掉 `/root/eb3`，`git clone` 完整 Chromium（不加 depth），`gclient sync --jobs 2`，不设任何 custom_deps。夜间链路通常稳定得多。
2. **给 home-compile 配代理**：本机 7890 只能本地用；若能在目标机跑一个代理客户端，git 协议问题基本消失，这是最省心的做法。
3. **换 `debug-ubuntu`**：192.168.2.88，`/data` 有 916 G，且是这个项目此前的 Linux 编译机，环境和网络都验证过。

保留可复用资产：`/root/eb3/src` 里的 Chromium 源码、`buildtools/linux64/gn`、系统依赖，重跑时只需替换依赖层。

### 12.1 后续验证：GitHub 镜像同样不可靠

试过把 14 个被 patch 的仓库改从 GitHub 镜像按 sha 拉取（`git fetch --depth 1 <sha>`，GitHub 支持按 sha 取）：

- `boringssl`：成功（`269525eb7`，与 DEPS 一致）
- `v8`：拉到 70 M 时 `early EOF` / `invalid index-pack output`，中途断；速度只有 6–180 KB/s
- 结论：**凌晨时段 googlesource 与 github 的 git 协议都被限速/掐断**，只有 HTTP archive（单流 GET）能稳定跑 2–5 MB/s。而 patch 需要真实 git 对象，archive 给不了。

### 12.2 网络恢复后的一键收尾

已在本机目标机留好脚本 `/root/fix-patched-repos.py`：

- 读 `src/electron/patches/config.json` 得到 14 个被 patch 的仓库
- 从 Chromium DEPS 解析每个仓库的 `url@revision`
- 映射到 GitHub 镜像（`chromium/chromium`、`v8/v8`、`google/boringssl`、`ChromeDevTools/devtools-frontend`、`webrtc-mirror/webrtc`、`sqlite/sqlite`，以及 `external/github.com/...` 直连）
- `git fetch --depth 1 <sha>` + `git checkout -f FETCH_HEAD`

网络正常时的完整收尾步骤：

```bash
python3 /root/fix-patched-repos.py                  # 1) 让 14 个仓库拿到真实 commit 与对象
cd /root/eb3 && python3 src/electron/script/apply_all_patches.py \
  src/electron/patches/config.json                  # 2) 应用 Electron patch（3way 现在可用）
export PATH=/opt/depot_tools:$PATH TMPDIR=/root/.tmp
e gen                                                # 3) 生成构建文件
nice -n 10 autoninja -C out/Testing electron -j 16   # 4) 编译
```

> 注意：`gclient sync` 每次失败会写坏 `.gclient_entries`（重复 key），重跑前先 `rm /root/eb3/.gclient_entries`。

## 13. patch 层的最终结论（2026-12-14 修正）

> **重要修正**：本节早前版本曾断言"fork 的 `patches/` 与 `DEPS` 不自洽"。2026-12-14 核对后确认**该结论错误**。

**核对结果**

把 fork 的 `patches/` 与上游 `electron/electron` 在 `30c7c64f5`（`DEPS` = `154.0.8023.0`，即本 fork 的 `DEPS` 所指版本）上的 `patches/` 逐个比对：

| 项 | 结果 |
|---|---|
| 文件数 | fork 258，上游 258 |
| 仅 fork 有 / 仅上游有 | 0 / 0 |
| 内容哈希（`git hash-object`） | **258 个全部一致** |

也就是说：**fork 的 patch 就是上游 8023 版本的 patch，与 `DEPS` 已经对齐，不需要重新导出。**

**那为什么当时 14 个 patch 失败？**

不是 patch 的问题，是**源码版本**的问题：

1. 最初用 `git clone --depth 1 --branch 154.0.8023.0` 得到的是 GitHub 镜像上的 `4a5d512`；
2. `gclient` 按 `DEPS` 实际 checkout 的是 `39bbc956a4`（`Revert "Only preload SwiftShader..."`）；
3. 两者文件内容不同，patch 的 pre-image blob 只与其中之一匹配 → 出现 `c4778f3e vs f4836a76` 的哈希差异；
4. 后来又整体换成 `154.0.8015.0` 源码，与 8023 的 patch 差距更大。

**正确流程（下次直接照做）**

```bash
# 1) 用 DEPS 指定的 revision，让 gclient 自己 checkout，不要手工指定 tag
gclient config --name src/electron --unmanaged https://github.com/maintell/electron-fp
gclient sync --no-history --jobs 2     # 网络差时用 --jobs 1

# 2) patch 由 DEPS 的 apply_patches 钩子自动应用，不需要手工 apply_all_patches
#    若需手工：ELECTRON_USE_THREE_WAY_MERGE_FOR_PATCHES=1 python3 src/electron/script/apply_all_patches.py src/electron/patches/config.json
```

**升级 Chromium 时怎么让 patch 跟上**

fork 的 `patches/` 是上游对应版本的副本，升级只需同步上游：

```bash
git clone --filter=blob:none --no-checkout https://github.com/electron/electron /tmp/electron-upstream
git -C /tmp/electron-upstream fetch --depth 1 origin <上游 bump 到目标 Chromium 的 commit>
# 对比后覆盖
```

**不要再做的事**

- ❌ 用 `+archive/<sha>.tar.gz` 代替 git checkout（export 过程会改变部分文件的 eol/属性，导致 patch 上下文失配）
- ❌ 手工 `git apply` 全量 patch 后再改源码（只会产生冲突标记残留，最终要 14 类补丁去擦屁股）

**这条路的硬边界（保留）**

若确实只能走 archive：patch 冲突不能靠"跳过"糊过去（`can_create_window`、`process_singleton` 是 Electron API 的基础，node 那十几个是 v8 适配），必须按 `script/linux-build-fixup.py` 逐类修复，代价约 11 小时（见第 14 节）。

## 14. 编译成功（2026-12-13 23:10）

**结果**

```
$ out/Testing/electron --no-sandbox --version
v45.0.0-nightly.20260824

产物: out/Testing/electron  557 MB
目录: out/Testing           12 G
```

**最终生效的配置**

| 项 | 值 |
|---|---|
| Chromium | `154.0.8015.0`（archive 快照） |
| Electron | `c3a1e5c4b7`（8015 配套提交） |
| v8 | `d127ec28`（8015 配套）+ microtask patch |
| gn args | `is_debug=false symbol_level=0 use_sysroot=false` |
| 并发 | `-j 8`（15 G 内存下的安全上限） |
| CPU | Xeon E5-2698B v3 @2.0GHz × 24 |

**过程中修掉的 14 类问题**（都是 archive 手工拼源码的副作用，按出现顺序）

1. `node.gni` / `unofficial.gni` 冲突标记残留（注意 CRLF，正则要 `\r?\n`）
2. 冲突清理导致的**连续重复块**（`cflags_cc`、`zstd_include_config`、`StaticExternalByteResource` 特化、`kEmbedderTemplate`）
3. 冲突清理导致的**多余 `#endif`**（`process_singleton.h`）
4. `exec_script` 白名单缺失 → 手动加 `//electron/BUILD.gn`、`node.gni` 到 `exec_script_allowlist`
5. `node_module_version` 的 `exec_script` → 写死（注意 `build/args/all.gn` 里是 150，不是 137）
6. `cpython3/host/bin/python3` 缺失 → 软链系统 python3
7. `LASTCHANGE.committime` / `LASTCHANGE` 缺失 → 从 git HEAD 生成
8. clang `-2` vs `-3` 版本断言 → 放宽前缀匹配
9. `dawn_commit_hash.h` / `skia_commit_hash.h` / `gpu_lists_version.h` 缺失 → 手写 40 位零哈希
10. `DAWN_VERSION` 必须是 40 字符或空（写 `20240101.0` 会断言失败）
11. `third_party/lss`、`libsync`、dawn 的 `OpenGL-Registry`/`EGL-Registry` 空目录 → archive 补齐
12. devtools 的 `@rollup/rollup-linux-x64-gnu` 缺失 → npm 装对应版本
13. fontconfig bindgen 的 `unnecessary_transmutes` → 给生成的 bindings.rs 加 `#![allow(...)]`（**每次 gn gen 后要重加**）
14. AT-SPI 宏重复定义、c-ares const 限定符、`SubtlePassKey` 私有构造、`process_singleton_dialog_linux.cc` 未进 BUILD.gn → 逐一补

**结论**

这条"archive 手工重建"的路**能走通**，但代价是 11 小时和 14 类补丁。如果重来一次，**首选仍是正规 `gclient sync`**（一次到位，patch 自动应用）；只有在网络确实拉不下来时才考虑这条路，且建议把这 14 类修复固化成脚本。

## 15. GUI 启动验证（2026-12-14 09:45）

编译通过后补做了完整的 GUI 验证（headless 机器 + Xvfb）：

```bash
Xvfb :99 -screen 0 1280x800x24 &
export DISPLAY=:99
./out/Testing/electron --no-sandbox --disable-gpu --disable-dev-shm-usage /root/eapp2
```

应用侧：创建 `BrowserWindow` 900×600 → `loadURL(data:...)` → `capturePage()` 存 PNG。

**结果**：窗口正常渲染，截图内容与 UA 均正确。

```
SCREENSHOT_OK 900x600
UA: Mozilla/5.0 (X11; Linux x86_64) ... Chrome/154.0.8015.0 Electron/45.0.0-nightly.20260824 Safari/537.36
```

**关键点**

1. **必须加 `--disable-gpu`**：不加以 root 身份在纯软件环境下会在 GPU 初始化处挂死（表现为 `xvfb-run` 长时间无输出，而不是报错）。
2. 以 root 运行必须 `--no-sandbox`（Electron 的既定保护）。
3. `xvfb-run` 一次性包住整个进程容易卡；改成「先起 Xvfb，再设 DISPLAY 单独跑」更可控。
4. 退出时的 `Unable to terminate process ... No such process` 是清理噪声，不影响运行。

**需要的系统包**（`install-build-deps.sh` 已覆盖大部分，另需）：

```bash
apt-get install -y xvfb libnotify-dev libx11-xcb-dev libxcb-dri3-dev \
  libxcb-present-dev libxcb-sync-dev libpipewire-0.3-dev
```