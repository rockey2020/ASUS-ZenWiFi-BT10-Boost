# AGENTS.md

在本仓库中工作时，请注意以下跨平台文件系统（尤其是 macOS / Windows 不区分大小写文件系统）与固件仓库相关风险：

## 1. 大小写敏感文件名冲突

本仓库的 Linux 内核与 `iptables` 源码中存在 **83 组**同一目录下仅大小写不同、内容完全不同的受管文件：

- `asuswrt/release/src-rt-5.04behnd.4916/kernel/linux-4.19`（15 组）
- `asuswrt/release/src/router/iptables-1.4.x`（30 组）
- `asuswrt/release/src/router/iptables-1.8.10`（38 组）

在不区分大小写的文件系统上检出时，这些文件会互相覆盖并导致 `git status` 持续显示约 83 个已修改（`M`）文件。这属于文件系统冲突假象，`.git` 对象库本身正常，不代表用户改动了这些文件。

**注意事项：**

- **不要全量暂存或全量提交**：严禁使用 `git add .`、`git add -A`、`git add -u`、`git commit -a`；只显式暂存本次任务实际修改的文件，提交前核对 `git diff --cached --name-status`，避免误提交这 83 组冲突文件。
- **不要反复还原工作区**：不要为了清空这些 `M` 状态而执行 `git checkout -- .`、`git restore .` 或 `git reset --hard`，在不区分大小写磁盘上只会循环覆盖另一方，且可能误删真实未提交改动。
- **不要使用全量 `git stash` / `git pull --autostash`**：会将这些假变更一并打包进 stash，后续还原时引发伪冲突。
- **不要改写配置或重命名文件**：不要设置 `git config core.ignorecase false`，严禁删除、合并或重命名上述大小写同名文件。
- **不要在不区分大小写磁盘上直接读写这 83 组冲突文件**：工作区中读到的内容可能属于它的大小写同名文件，直接编辑会改错目标。

## 2. 其他跨平台仓库注意事项

- **构建目录需区分大小写且面向 Linux 环境**：不要将不区分大小写的宿主机挂载目录直接作为固件构建目录；日常确定性构建请使用 `tools/bt10-fast-build.sh`（在 Linux Docker 容器 `bt10-builder:local` 内以只读挂载宿主机仓库、隔离可变构建态，默认 `--source head`，可选 `--source worktree`；Phase 2c 按内核路径最后一次提交时间确定 `KERNEL_EPOCH` 并与外层 `SOURCE_DATE_EPOCH` 解耦，纯用户态或纯文档迭代直接复用缓存的 `4.19.294` 内核与 3 个 Tier 0 `.ko`）；离线完整 SDK 副本脚本 `tools/prepare-bt10.sh` 从 `HEAD` 检出，未提交改动不会进入构建。
- **换行符（LF）**：Shell 脚本、Makefile、C/H 源码及配置保持 `LF`，避免引入 `CRLF`。
- **文件权限位**：不要误提交整批无意义的权限位变更，也不要破坏脚本原有的可执行权限。
- **符号链接与空目录**：`asuswrt/` 中存在大量符号链接及 `tools/asus-empty-dirs.txt` 记录的空目录，不要将其替换为普通文件或随意删除。
- **Git LFS 指针**：`asuswrt/release/src-rt-5.04behnd.4916/toolchains/brcm/` 下为 Git LFS 指针文件，不要误判为损坏文件而改写或删除。
