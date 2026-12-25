# 构建与组件来源

[返回首页](../README.md) · [固件空间](updates.md#固件空间) · [回归测试](testing.md)

## asus-2026.10 的构建范围

[main 起点](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/commit/6ef9f9fdc0653eb474ac7391975d17b1c273c4b55425bc1cd60752fa0943ee05)对应 [asus-2026.9](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/releases/tag/asus-2026.9)。[本版源码与测试](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/commit/0b9c4907787bf27ff3a9178c1fea09ad008d5a5ffef4ef632096df8241b836b8)包含双端采集器、管理接口、网络工具标签和 AiMesh 跳转。正式标签还包含文档更新。见[软件验收报告](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/releases/download/asus-2026.10/BT10-asus-2026.10-validation.md)。

| 项目 | 值 |
| --- | --- |
| 运行时版本 | `3.0.0.6.102_39437-sb11410-asus-2026.10` |
| 手动升级文件 | [BT10_3.0.0.6_102_39437-sb11410-asus-2026.10_nand_squashfs.pkgtb](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/releases/download/asus-2026.10/BT10_3.0.0.6_102_39437-sb11410-asus-2026.10_nand_squashfs.pkgtb) |
| 大小和 SHA-256 | 60,529,592 字节（57.73 MiB），`6d9326ffe833867de98da936f80c590845f1861fffe5b75c0d202c54d9b72611` |
| `sbin/rc` | `de58f8eb268ccee71696b57ad5819aa29d7194889b91e5e9b77645b6e6700ee0` |
| `usr/lib/libshared.so` | `c76439376ef58c5618cdff86274e4dc100ab1766917539281a5d682fba99dc1c` |
| `usr/sbin/bt10-diag` | `04c4e0804e581f17edecfd075ca30e05092bd91d7226a9d3e128f1b0e5d6e4ab` |
| `usr/sbin/httpd` | `ec6279c9d69b3846033de88f524619fe0f803006745894c981d501c1dc0d265b` |
| `www/Main_WirelessDiag_Content.asp` | `ac5624fa0c29e110c0c8657c378b0efb83f2960083d1ca4a7bc3f4c1e2d34b3e` |
| `www/aimesh/aimesh_topology.html` | `7bc9b9712c40d77a12afbe7847d2e39ae9d5da8b2ebab46aae58c6a121b391b6` |
| `www/js/bt10-wireless-diag.js` | `36f91b7f07d6190348c97ea48d660dee02c217f9150fefa2bd878f200d51a0c5` |
| `www/require/modules/menuTree.js` | `7bdb6f0e3df1fb93c1c4774666cfaa647014d17a9f64b05ab9db2d580e958c23` |

本版使用 BT10 SDK 增量交叉编译 `rc`、`httpd`、`libshared.so` 和 `bt10-diag`。在校验过的 `asus-2026.9` 根文件系统中替换五项并新增采集器、独立 ASP 页面和脚本，复用原启动镜像、内核、无线驱动、`bt10-probe` 和 `bt10-bhd`。以 1 MiB 块、XZ 和 ARM BCJ 重建 SquashFS，生成 NAND 升级包。解包检查两层 FIT 的八项散列、启动镜像、根文件系统树和权限。此增量流程未从头编译整套专有组件。

## asus-2026.9 的构建范围

[main 起点](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/commit/1af70b14b35387544f897f6c0de20c20aada269bb1b5fb3acc900e06aca27b7c)对应 [asus-2026.8](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/releases/tag/asus-2026.8)。使用[本版运行代码与测试](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/commit/fd7976e0d678c240d41c57a8784d7e98fb65f7cac2c77ce1869c08ecf25959ca)编译，发布标签仅追加文档。见[本版软件验收报告](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/releases/download/asus-2026.9/BT10-asus-2026.9-validation.md)。

| 项目 | 值 |
| --- | --- |
| 运行时版本 | `3.0.0.6.102_39437-sb11410-asus-2026.9`，`RT_RCNO` 为 `NULL` |
| 手动升级文件 | `BT10_3.0.0.6_102_39437-sb11410-asus-2026.9_nand_squashfs.pkgtb` |
| 大小和 SHA-256 | 60,496,824 字节，`29ed35786e338faeaf10f79fe84a72000c1314d5623c316f19121a24ea56532d` |

1. 核对上版正式包的 SHA-256（见下一节）。解包后与上版构建结果对照。使用已配置的 BT10 SDK 和 GCC 10.3.0 ARMv7 softfp 工具链，设 `BUILD_TIME="Thu Dec 24 23:50:23 UTC 2026"`，执行 `rt_ver`。重编带版本号的共享库、含 Smart Haul 的 `rc` 和回程整形守护进程 `bt10-bhd`。
2. 按原权限替换三个 ARM 文件，更新经过机型筛选的 AiMesh 页面并核对翻译标记。沿用上版的启动镜像、内核、闭源无线固件、`httpd` 和 `bt10-probe`。本版采用增量构建。下方的通用 SDK 构建命令用于开发，复现本版还需要相同的底包和打包参数。
3. 按原顺序与权限生成 1 MiB 分块的 XZ/ARM SquashFS 和 NAND FIT。核对两层 FIT 共 8 项摘要、4,052 个条目的路径、类型、权限、属主、链接及解包内容。与上版相比，只有下表四个文件的内容发生变化。

| 路径 | SHA-256 |
| --- | --- |
| `/sbin/rc` | `25464070a0a1cc7f0bd33030293766b1ee53cc81b49071c7d32ba7a6d96e0caa` |
| `/usr/lib/libshared.so` | `39b4815a430ae9355b4d1d19e22b721137c38ac1c5bb960fd4e22012ba14fd47` |
| `/usr/sbin/bt10-bhd` | `f7168ea747104eac919ce86c964eb16a283f63fe76020e6e80435be58bf9408e` |
| `/www/aimesh/aimesh_topology.html` | `14dbddc9dd17199bcca5b7f18614f1a7ff1abdf359e849ee5dde498e9606851e` |

## asus-2026.8 的构建范围

[该版 main 起点](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/commit/58ced4a1695a0ea385bd92183da2c349dd04ada9b963c63ac6da715f11153c9a) 对应 [asus-2026.7](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/releases/tag/asus-2026.7)。[本版运行代码与测试](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/commit/146d3d96aec849ff0757a10d70a3c7f519e335f7a328d48d39594ea8590b45c7)用于编译。发布标签仅追加说明文档。见[本版软件验收报告](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/releases/download/asus-2026.8/BT10-asus-2026.8-validation.md)。

| 项目 | 值 |
| --- | --- |
| 运行时版本 | `3.0.0.6.102_39437-sb11410-asus-2026.8`，`RT_RCNO` 为 `NULL` |
| 手动升级文件 | `BT10_3.0.0.6_102_39437-sb11410-asus-2026.8_nand_squashfs.pkgtb` |
| 大小和 SHA-256 | 60,492,728 字节，`585dc535ed8bf277717e167173e1eeb8f935eb48328265b50874ca27b95a6a88` |

1. 核对上一版正式包的 SHA-256（见下一节），解包并与原构建结果逐项比对。使用已配置的 BT10 SDK 和 GCC 10.3.0 ARMv7 softfp 工具链，设 `BUILD_TIME="Thu Dec 24 22:19:06 UTC 2026"`，执行 `rt_ver` 并重新编译下表五个 ARM 文件。
2. 按原安装权限替换编译产物，更新经过机型筛选的 AiMesh 页面，核对翻译标记。内核、启动镜像、闭源无线固件及其他文件沿用上一版。构建仍是增量方式。
3. 按原顺序和权限打包 1 MiB 分块的 XZ/ARM SquashFS 与 NAND FIT。复验两层 FIT 共八个摘要、4,052 个条目的类型、路径、权限、链接和解包内容。对照底包，仅下表六个文件有内容变化。

| 路径 | SHA-256 |
| --- | --- |
| `/sbin/rc` | `83b3016df418b72641cd1768c0462af077f97439a177fcf13ec57cc133dbef83` |
| `/usr/lib/libshared.so` | `f7b7b5d0a16d28f3c16a1fa02c6d09a1747c2d2c5e1613c8a8cc0b29dd45a40d` |
| `/usr/sbin/bt10-bhd` | `dc40df4d2e93254bcf8cd790e0dbbad6950a6e65459c7390cdce81fc0d968323` |
| `/usr/sbin/bt10-probe` | `fce9700cb3fb712c43ff1bf500ca228b79cf169255f90ae662a1f26fddf43777` |
| `/usr/sbin/httpd` | `0b64a8303a635dd1d69aabc2f4f4e1dff31161fa40713fc514ed838f4f1bfc9e` |
| `/www/aimesh/aimesh_topology.html` | `7fe53a3ded15377041523bcb4fd3a5a49fe15ecc8ba76e9ae9085dce7a4a46d7` |

## asus-2026.7 的构建范围

基于 [main 的起点](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/commit/fe5a554fec35fe2288b61e86dc1138475b4cae525eb956fb0776210155e7ddbc) 合入[运行代码与回归测试](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/commit/d05d9c4d5770c03f19d2e1437206a79a51046ce0afb1e26d2b9851f940af0453)。构建时校验 [asus-2026.6 正式包](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/releases/tag/asus-2026.6)，其摘要见下一节。发布标签在运行代码提交之上只增加文档。详见[本版验收报告](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/releases/download/asus-2026.7/BT10-asus-2026.7-validation.md)。

| 项目 | 值 |
| --- | --- |
| 运行时版本 | `3.0.0.6.102_39437-sb11410-asus-2026.7`，`RT_RCNO` 为 `NULL` |
| 手动升级文件 | `BT10_3.0.0.6_102_39437-sb11410-asus-2026.7_nand_squashfs.pkgtb` |
| 大小和 SHA-256 | 60,484,536 字节，`6543c60b5b6c9a67c1257952ec2fb504008012f8e30fa1742beb879441a0338f` |

1. 用配置好的 BT10 SDK 和 GCC 10.3.0 ARMv7 softfp 工具链执行 `rt_ver`，设置 `BUILD_TIME="Thu Dec 24 21:32:04 UTC 2026"`。重新编译 `libshared.so`、`rc`、`bt10-bhd`、`bt10-probe` 与 `httpd`，移除调试符号，保留各文件安装权限。
2. 替换这五个文件和 `wlinc.sh`。把回程监控、MLO 站点卡片及缺测处理同步到机型筛选后的 AiMesh 页面，保留 293 处翻译标记和原有机型条件。对比[源码与测试](testing.md#无线回程专项测试)。其余组件、启动镜像、内核和闭源无线固件沿用已校验的底包。
3. 按原版排序与权限重新生成 1 MiB 分块的 XZ/ARM SquashFS 和 NAND FIT，校验双层 FIT 共 8 项摘要。解包复核 4,052 个条目、权限、链接、全部内容与 ARM 运行库。只有下表 7 个文件与底包不同。

| 相对上一版有变化的路径 | SHA-256 |
| --- | --- |
| `/bin/wlinc.sh` | `11c8e2640ed38f5955f0afce4d4b8286a2ffe35c43c753e426c59c5e6ca18693` |
| `/sbin/rc` | `51b49ba322f759f9cc900067418ffd883100c7970550798b24f12c2997de4918` |
| `/usr/lib/libshared.so` | `fa0407db7c9ea481161009af42bd1d81b7eb2d61d33e0f6f209f3308865bcb52` |
| `/usr/sbin/bt10-bhd` | `6bab7d4170e98c702245c79ef2827bb22d695c199bfd6dda0556291d393da915` |
| `/usr/sbin/bt10-probe` | `7ac500e814b0442f73bf16a6909f9004112744698f12873a4dd740627cefa1ba` |
| `/usr/sbin/httpd` | `903cb72984189c2b6e3d33fa2315771f58765d4306bf7ae154cca1ed470f10e7` |
| `/www/aimesh/aimesh_topology.html` | `75130b947913348f1b751c8b60b5cb62acad0dcb555cf270c39d07889f880a77` |

## asus-2026.6 的构建范围

从 [main 基线](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/commit/65da1c8f722486a937173baf26cf4eb5c2c5634cd673330b46159454d8fd62e7)合入[本版代码](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/commit/e09118042e88cfac331470b8fbe296a3a34e496c818443dcbf66ea5e35021395)。构建使用已核验的 [asus-2026.5 正式包](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/releases/tag/asus-2026.5)，其 SHA-256 见下节。发布提交仅更新文档、电脑端离线速率建议工具及其测试，不改变设备上运行的代码。见[软件验收报告](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/releases/download/asus-2026.6/BT10-asus-2026.6-validation.md)。

| 项目 | 值 |
| --- | --- |
| 运行时版本 | `3.0.0.6.102_39437-sb11410-asus-2026.6`，`RT_RCNO` 为 `NULL` |
| 手动升级文件 | `BT10_3.0.0.6_102_39437-sb11410-asus-2026.6_nand_squashfs.pkgtb` |
| 大小和 SHA-256 | 60,468,152 字节，`5ebe1dbf21f560ebfcae0face74589ba823d773ddfd9ce141dfc9450d8dbf928` |

1. 在已配置的 BT10 构建树上用 ARMv7 softfp GCC 10.3.0 和 `BUILD_TIME="Thu Dec 24 20:34:36 UTC 2026"` 更新版本，编译 `libshared.so`、`rc`、`bt10-bhd` 和 `httpd`，移除符号。以该提交重新编译守护进程，比对二进制内容。
2. 安装这四个 ARM 文件和回程脚本，将新监控和 MLO 信息同步至已按机型筛选的 AiMesh 页面，保留原有的 293 处翻译标记。编译范围为增量构建，沿用底包的启动镜像、内核、闭源无线组件和其余文件。
3. 重新压缩 1 MiB 分块的 XZ/ARM SquashFS、生成 NAND FIT 并解包。核对 8 项 FIT 摘要、4,052 个路径、权限、属主、链接和内容差异。对成品执行[回归测试](testing.md#无线回程专项测试)。

| 变动路径 | SHA-256 |
| --- | --- |
| `/sbin/rc` | `2d40d5a024e5b43be5bd41913106ca360dd618a37453e06a804a5712b2e431a4` |
| `/usr/lib/libshared.so` | `5e4a3dff095758adc0a7f9a3045d3bb551b341f9f54d2c525e7a36f0245c4d4e` |
| `/usr/sbin/bt10-backhaul-qos` | `fe9fc6c6efa62e5b014d42164c47fbbfa96995f9424c209b56841914f0aae389` |
| `/usr/sbin/bt10-bhd` | `3668a38017ec9157a6765e7c7d3fc62827eb84772593fb307fc00e219aa95844` |
| `/usr/sbin/httpd` | `f7855fb02fc25def727d91cea6a316b909f69fb7b09d025c56d6f7a9d798411c` |
| `/www/aimesh/aimesh_topology.html` | `b348350ab44f1d95a199f5f5cbbb6c3d034a72198835bfb9e30228404012db5f` |

## asus-2026.5 的构建范围

从 [main 基线](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/commit/18bf5b8813adb4e68803cb89790adc7e58a8e844d7962e4c7ba655b5d4483cfb) 合入[本版代码](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/commit/381387e33fd97757c06a34f2755f07f9a9f08ea15d18b81edddccc304ee463cc)，以 [asus-2026.4 正式包](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/releases/tag/asus-2026.4)为底包增量构建。底包 SHA-256 为 `4ec48249d827f051f8a37673c41803734d50017cf10a018ea48941662198c531`。发布标签在构建提交上只增加文档。见[软件验收报告](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/releases/download/asus-2026.5/BT10-asus-2026.5-validation.md)。

| 项目 | 值 |
| --- | --- |
| 运行时版本 | `3.0.0.6.102_39437-sb11410-asus-2026.5`，`RT_RCNO` 为 `NULL` |
| 手动升级文件 | `BT10_3.0.0.6_102_39437-sb11410-asus-2026.5_nand_squashfs.pkgtb` |
| 大小和 SHA-256 | 60,459,960 字节，`9a13b929322e6aff2f88de281bd6f1e355b8046c51d7fd0fb67c52919471361f` |

1. 在已配置的 BT10 构建树上用 ARMv7 softfp GCC 10.3.0 和 `BUILD_TIME="Thu Dec 24 19:37:08 UTC 2026"` 生成版本信息，重编默认表、版本及相关服务对象，重新链接 `rc` 和 `libshared.so`。将拓扑、队列、控制算法及守护进程编译为 `bt10-bhd`，对 ARM 文件去符号。
2. 更新下表前三处文件并安装 `/usr/sbin/bt10-bhd`，新程序权限为 0500。保留底包的内核、设备树、引导程序、闭源模块和其他文件。按原有 XZ 参数压缩 SquashFS，重新生成 NAND FIT。此次没有从零编译完整 SDK。
3. 从成品重新解包，对照全部 4,052 个路径、文件内容和链接，验证两层 FIT、启动镜像和[无线回程专项测试](testing.md#无线回程专项测试)。实机适用范围仍受限于底包提供的无线固件版本。

| 变动路径 | SHA-256 |
| --- | --- |
| `/sbin/rc` | `1f6dc00061d94dcb01b58eacb347c8cdb86ad8b84a16ea533820b11d42030cfc` |
| `/usr/lib/libshared.so` | `a715361972a47d95f446c4f8c7e5b2b19b5ce851415ef7dfe806a5e42adcbc96` |
| `/usr/sbin/bt10-backhaul-qos` | `0f65f5c136f3c2a5b102afa614a67701aad4aa272fb4d7d645121b76369d1c1b` |
| `/usr/sbin/bt10-bhd` | `3eb31bf8d1c03f3cc4cfdfea72a2895e19c6200f077896961c2b618c9a921f45` |

## asus-2026.4 的构建范围

| 项目 | 本版取值 |
| --- | --- |
| 机型与构建目标 | ASUS ZenWiFi BT10，`96766GW.BT10` |
| 运行时版本 | `3.0.0.6.102_39437-sb11410-asus-2026.4`，`RT_RCNO` 为 `NULL` |
| 手动升级文件 | `BT10_3.0.0.6_102_39437-sb11410-asus-2026.4_nand_squashfs.pkgtb` |
| 验收记录 | [软件验收报告](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/releases/download/asus-2026.4/BT10-asus-2026.4-validation.md) |

从 [main 的基线提交](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/commit/92fcf5695c87aff7417dcfe010d83d7958c888fb2bd4d3f310b7692612a56e44) 开始，使用[构建提交 `8702cf486`](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/commit/8702cf4868f6eb1c25dd81bc2eb1b7a7882dfc4b94016ee10aa2a5c7dfed9dff) 的源文件、版本和测试。发布标签在其后补入文档。以 [asus-2026.3 正式包](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/releases/tag/asus-2026.3) 为增量基线，SHA-256 为 `8c3f7affcd026a77544274f0bfc3a3286a729b1806043a25750047929f639000`。本次没有全量重编 SDK。

1. 使用已配置的 BT10 构建副本和 ARMv7 softfp GCC 10.3.0。运行 `rt_ver`，传入 `RCNO=`、`EXTENDNO=39437-sb11410-asus-2026.4` 和 `BUILD_TIME="Thu Dec 24 18:48:29 UTC 2026"`。重编默认表、版本对象及受影响的 rc、httpd 对象，链接 `libshared.so`、`rc`、`httpd`，另编译 `bt10-probe`，用 `arm-linux-strip` 去符号。
2. 更新 `wlinc.sh`。把[拓扑页](../asuswrt/release/src/router/www/aimesh/aimesh_topology.html)的 BT10 监控区块、标签选择、MLO 质量判断和提示改动同步到上版已经过 ASUS 机型筛选的页面，保留既有翻译标记。新增探测程序模式 0500、[队列试验脚本](../tools/bt10-backhaul-qos.sh)模式 0755。其余路径、权限、所有者与链接目标保持不变。
3. 沿用上版 bootfs、内核、无线微码、OpenSSL 修复及内置数据。用仓库的 BT10 SquashFS 工具、1 MiB 块、XZ、ARM BCJ 和原有排序规则重新压缩，再用 SDK 的 U-Boot 工具生成 NAND FIT。用独立的 U-Boot 和 SquashFS 工具[解包复核](testing.md#校验并解包固件)。打包时间会影响整包摘要。

| 发生变化或新增的路径 | SHA-256 |
| --- | --- |
| `/sbin/rc` | `fd450412343916c5527d917c03d9478dcbf455296fb97e829bb0c4975de02fe9` |
| `/usr/sbin/httpd` | `9376fe6c4b1028123b7b7aead3f435acd4cf2d8d2ec2372bd8cf11af1b845922` |
| `/usr/lib/libshared.so` | `aca83635a251e1b63335ea3564df8cce48350dd6f65aed0974b1afa6967be2e8` |
| `/bin/wlinc.sh` | `2e661e879b17d2de7bd74a71779a16750575118d687b3a40ff8cb78643393a66` |
| `/www/aimesh/aimesh_topology.html` | `99fc472838fb61891d217d022c0e83589e8a4bd45ab2e4b124ec41b128d3289c` |
| `/usr/sbin/bt10-probe` | `74cb0c7d4894048484c2c4f96e4db5e1b60cd527c8250c799ef98e01b7bbd12f` |
| `/usr/sbin/bt10-backhaul-qos` | `79a7e4dc9446c6846d1599842e45ca74e1499eddba799790e58950c59a9b094b` |

本版包含 `6726b0`，未包含原厂另带的 `6717a0` 无线固件。尚未验证不同硬件批次的刷写与组网。

## asus-2026.3 的构建范围

| 项目 | 本版取值 |
| --- | --- |
| 机型与构建目标 | ASUS ZenWiFi BT10，`96766GW.BT10` |
| 运行时版本 | `3.0.0.6.102_39437-sb11410-asus-2026.3`，`RT_RCNO` 为 `NULL` |
| 手动升级文件 | `BT10_3.0.0.6_102_39437-sb11410-asus-2026.3_nand_squashfs.pkgtb` |
| 验收记录 | [软件验收报告](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/releases/download/asus-2026.3/BT10-asus-2026.3-validation.md) |

该版在 [asus-2026.2 正式包](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/releases/tag/asus-2026.2) 上增量构建，基线文件的 SHA-256 为 `cab88f7da1467f974b5dc420517a2e76027669b4b0fd3b0074e74f759eeb6078`。沿用基线的 `bootfs` 和内置规则，根文件系统中只有下列两个库的内容变化。此次未全量重编 SDK。

构建提交 [`0f0947548`](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/commit/0f0947548644d28a5ae5ca9844d12d984d8a47c3b28b781ab6836a1a7642b799) 仅在父提交 [`2effd6a7f`](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/commit/2effd6a7f7c5cb2884635eebbbd75b5f8dab9cc2364fe5367e4c85261d899282) 上更新 `VERSION`。发布标签另含文档更新。

| 镜像中的文件 | SHA-256 |
| --- | --- |
| `/usr/lib/libcrypto.so.1.1` | `e71b2f0d0d0f191d780bf0543acb631ed8591fb2493589d953eb2c17ac242900` |
| `/usr/lib/libshared.so` | `ffdae0617fd5789904640006afabc1275a7544b0e7e05b04ead1ccf7c455b449` |

1. **OpenSSL**　用 `git archive` 导出构建提交的 [openssl-1.1](../asuswrt/release/src/router/openssl-1.1/)，对照 Git 树和已核验的 SDK 构建目录逐项检查 3,098 个输入文件。仅复用 SDK 的 `configdata.pm` 和 `Makefile`，确认目录中没有旧的 `*.o` 后，用 `SOURCE_DATE_EPOCH=1798113509 make -j4 build_libs` 重新编译两个库的全部对象。用 `arm-linux-strip` 去除符号后，`libcrypto.so.1.1` 与独立复编结果一致，`libssl.so.1.1` 与基线逐字节一致。
2. **libshared.so**　沿用上版的 BT10 配置和 ARMv7 softfp GCC 10.3.0，用 `rt_ver` 生成正式版头文件，指定 `RCNO=`、`EXTENDNO=39437-sb11410-asus-2026.3` 和 `BUILD_TIME="Thu Dec 24 17:31:15 UTC 2026"`。重编 `defaults.o`、`version.o` 后链接 `libshared.so`，再以相同时间重编该库的 43 个对象并重新链接。两次去除符号后的库逐字节一致。
3. **打包**　按原权限替换两个库，沿用下节第 4、5 步的 SquashFS 与 FIT 打包参数。整包包含打包时间，库文件复编一致不保证整包哈希相同。

无线固件使用源码提供的 `6726b0`。原厂 39437 升级包另含 `6717a0`，该版未包含。软件验收未覆盖实机刷写、无线组网、硬件加速或紧急恢复。

## asus-2026.2 的构建范围

以下为 [asus-2026.2 软件验收报告](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/releases/download/asus-2026.2/BT10-asus-2026.2-validation.md) 对应的历史构建记录。该版基线为 [asus-2026.1 的 NAND SquashFS 升级包](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/releases/tag/asus-2026.1)，SHA-256 为 `20c84faed7dbdd33ac6b80c0a676f5dc4a903528654c1812233d5066ba1397ac`。沿用其 `bootfs` 和根文件系统中未变动的组件，按 asus-2026.2 源码交叉编译受影响的组件，更新内置规则，再生成 SquashFS 和外层 FIT。

构建提交为 [`891c32ba9`](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/commit/891c32ba954071c9acfbc314b4435174fe9818ec2f00d77c0c47f89ee8cb690b)，仅在 [`4a41c940e`](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/commit/4a41c940eb79e7513b7024bb8489fceec4ab04f632b64ac38fddfdfd7782f222) 上更新 `VERSION`。发布标签另含文档更新。以下是当时在 Debian 13 x86_64 上实际使用的步骤。

1. 用下文的工具链和 `tools/prepare-bt10.sh` 准备构建副本。在副本的 `src-rt/Makefile` 中将 `setprofile` 后的 `all` 改为 `rt_ver`，用 `bt10-make bt10` 生成机型配置和正式版头文件。补齐 zlib、json-c、OpenSSL、CMS 和 BCM6766 DPI 所需头文件，并执行 `router/rc` 的 `PB` 目标。
2. 通过 SDK 和 router 两级 Makefile 传入机型配置，使用 GCC 10.3.0 ARMv7 softfp 交叉编译 `shared/libshared.so`、`rc/rc`、`rc/bt10-geo-update`、`rc/bt10-core` 和 `httpd/httpd`。链接时使用基线根文件系统提供的库。用 `arm-linux-strip` 去除调试符号，按原权限替换五个文件。构建时未修改 shared、rc、httpd 和 singbox 目录中受版本管理的源码或 Makefile。
3. 在根文件系统副本中执行 [feeds/install.sh](../asuswrt/release/src/router/singbox/feeds/install.sh) 和 [geo/install.sh](../asuswrt/release/src/router/singbox/geo/install.sh)。与上版对照，只有上述五个 ARM 文件、四份补强 SRS 和对应的 `NOTICE.txt` 内容发生变化。
4. 以 [squash-order.py](../asuswrt/release/src/router/singbox/squash-order.py) 生成排序文件。使用 SDK 的 `bt10-mksquashfs` 及参数 `-noappend -all-root -comp xz -b 1M -Xbcj arm -always-use-fragments -sort bt10.sort` 重新压缩。普通用户解包时会去掉 BusyBox 的 setuid 位，打包用 `-p 'bin/busybox m 4755 0 0'` 在镜像中恢复。用 `unsquashfs -lln` 直接核对两份镜像的权限。
5. 使用 SDK 的 U-Boot 2019.07 宿主工具 `mkimage` 和 [generate_bundle_itb_base](../asuswrt/release/src-rt-5.04behnd.4916/bootloaders/build/work/generate_bundle_itb_base)，按机型设置 `BT10` 和 `ASUSFLAG#1`。以芯片 `6766`、配置 `96766GW` 和 `rev=a0+;ip=ipv6,ipv4;ddr=ddr3,ddr4,lpddr4` 生成 NAND SquashFS 升级包，不附带独立 loader。

固定首次编译的构建时间后，在第二个干净副本中重新交叉编译。五个去除调试符号的 ARM 文件均与首轮产物和打包目录逐字节一致。该比对只覆盖这五个文件，整包会记录新的打包时间。

asus-2026.2 的变更同时涉及[补强规则文件](../asuswrt/release/src/router/singbox/feeds/)和[本地规则选择逻辑](../asuswrt/release/src/router/singbox/geo/store.h)。只更换四份 SRS 文件会保留旧的选择逻辑。增量构建时需检查 [rc 及更新程序](../asuswrt/release/src/router/rc/Makefile)和 [httpd](../asuswrt/release/src/router/httpd/Makefile) 对 `store.h` 的依赖，确保使用对应版本的 `FEEDS_BUILTIN` 和 `feeds_active()`。

## 构建准备

以下说明适用于从源码分阶段构建 SDK。**从干净检出到完整镜像的一次性构建尚未验证。** 使用普通用户在 Linux x86_64 上构建，主要用户空间程序面向 ARMv7 softfp。以下命令从仓库根目录用 Bash 执行。工具链和构建副本分别使用独立目录，路径仅使用英文字母、数字、斜杠、点、下划线和连字符。

- **宿主工具**　准备 GNU Make、GCC/G++、Bash、Git、Python 3、Perl、curl、patch、Autoconf、autoconf-archive、Automake、Libtool、Flex、Bison、gawk、bc、CMake、gettext、autopoint、rsync、cpio、xxd、pkg-config、设备树编译器、U-Boot 工具、unzip 和 SquashFS 工具。开发库包括 ncurses、zlib、LZO、liblzma、UUID、libelf、libltdl 和 OpenSSL。另见[华硕原始依赖说明](../asuswrt/README.TXT)和[SDK 预检](../asuswrt/release/src-rt-5.04behnd.4916/build/prebuild_checks.mk)。
- **网页工具**　`LnxCodePrep`、`LnxDictPrep`、`LnxHtmlEnumDict`、`LnxHtmlPrep` 和 `LnxRmvTabs` 需要 32 位 x86 运行环境。构建 `asus-2026.1` 时，在 Debian 13 上使用 `qemu-i386` 和 `libc6-i386`、`lib32gcc-s1`、`lib32stdc++6` 提供的加载器与运行库。网页处理结束后检查日志、残留的 `.new` 文件及页面功能，尤其要检查含长行的 JavaScript。
- **AdGuard Home**　准备 Go 1.27.5、Node.js 24、npm 和 GNU patch。首次编译需要下载 Go 模块与 npm 依赖。[构建脚本](../asuswrt/release/src/router/adguardhome/build-bt10.sh)校验 `AdGuardHome-1.0.3.tar.gz`，应用 `bt10/native.patch`、`bt10/settings.go` 和 `bt10/subscriptions.go`，编译面板和 ARMv7 主程序。

### 交叉工具链

[SDK 工具链目录](../asuswrt/release/src-rt-5.04behnd.4916/toolchains/brcm/)的三个 GCC 10.3 归档在本仓库中均为 Git LFS 指针。以下命令获取 SDK 构建所用的 [Asuswrt-Merlin 工具链](https://github.com/Asuswrt-Merlin/am-toolchains)。未确认它和华硕原始二进制逐字节相同。

```bash
toolchain="$HOME/am-toolchains"
git clone --filter=blob:none --no-checkout https://github.com/Asuswrt-Merlin/am-toolchains.git "$toolchain"
git -C "$toolchain" sparse-checkout set --cone \
  brcm-arm-hnd/crosstools-{arm_softfp,arm,aarch64}-gcc-10.3-linux-4.19-glibc-2.32-binutils-2.36.1
git -C "$toolchain" checkout --detach 534d20bd56e90838e4aeeacfcd9cb80199545ac1
```

## 正式版编号

重建已发布固件时，请检出对应标签，如 `asus-2026.10`。`main` 的内置规则会随[规则同步](updates.md#仓库同步)更新，单看 [VERSION](../VERSION) 无法确定规则内容。以下命令只读取当前检出的编号，无需查询 GitHub。

```bash
python3 tools/bt10-version.py current
python3 tools/bt10-version.py extendno
```

本版分别输出 `asus-2026.10` 和 `39437-sb11410-asus-2026.10`。仅在准备**新的正式版**时，使用已登录的 GitHub CLI 查询 Releases，再写入新编号。

```bash
python3 tools/bt10-version.py next
python3 tools/bt10-version.py prepare
```

[编号脚本](../tools/bt10-version.py)按 UTC 年份统计标签为 `asus-YYYY.N` 的已发布正式版，排除草稿和预发布。同年取最大序号加一，新年从 1 开始。发布记录和年份不变时，重复准备得到同一编号。查询失败或编号将倒退时保留原文件。准备新版本后先提交 `VERSION` 和源码，发布前再次确认 `next` 与 `current` 一致。发布成功后 `next` 会指向下一版。

## 构建命令

[准备脚本](../tools/prepare-bt10.sh)检查三个交叉编译器，复制当前 Git 提交并恢复空目录。它在副本中调整工具链路径，为 GCC 14 及以上版本设置宿主编译兼容参数，并生成带 `RCNO=` 和 `EXTENDNO` 的 `bt10-make`。未提交的文件不会进入构建副本。下列 `build` 目录必须尚不存在。

```bash
set -e
umask 022
build="$HOME/bt10-build"
tools/prepare-bt10.sh "$build" "$HOME/am-toolchains/brcm-arm-hnd"
sdk="$build/asuswrt/release/src-rt-5.04behnd.4916"
profile="$sdk/targets/96766GW"
export BT10_AGH_BINARY="$build/AdGuardHome-armv7"
sh "$build/asuswrt/release/src/router/adguardhome/build-bt10.sh" "$BT10_AGH_BINARY"
"$build/bt10-make" bt10
```

这是 SDK 构建入口。分阶段排错时可分别调用 `kernelbuild`、`mk-rc` 和 `dnsmasq-install` 等目标，需先有 BT10 配置和相应依赖。BT10 的 [rc 规则](../asuswrt/release/src/router/Makefile)已声明 `zlib`、`curl` 依赖。若编译更新程序时缺少 `zconf.h`，请检查 zlib 的配置和构建日志。

### 原厂补件与最终打包

基线固件中的 `/usr/sbin/dhd`、`/bin/FcStats.sh` 和 `/usr/sbin/public.pem` 来自[华硕 39437 原厂升级 ZIP](https://dlcdnets.asus.com/pub/ASUS/wireless/ZenWiFi%20BT10/FW_ZenWiFi_BT10_300610239437.zip?model=ZenWiFi%20BT10)。本版沿用这三个文件。从源码构建时，准备脚本不会自动提取。将 ZIP 保存为 `$HOME/FW_ZenWiFi_BT10_300610239437.zip`，使用前面的 `build` 和 `profile` 变量。以下步骤适用于已完成用户空间安装、`fs.install` 已就绪的构建副本。

```bash
set -e
stock="$HOME/FW_ZenWiFi_BT10_300610239437.zip"
echo "c180fe149007b0d9909e4002f5a27df81ad02616678949813ebd6d2617db5f02  $stock" | sha256sum -c -
work=$(mktemp -d)
unzip -p "$stock" '*.pkgtb' > "$work/stock.pkgtb"
dumpimage -l "$work/stock.pkgtb"
dumpimage -T flat_dt -p 1 -o "$work/rootfs.img" "$work/stock.pkgtb"
unsquashfs -d "$work/root" "$work/rootfs.img" usr/sbin/dhd bin/FcStats.sh usr/sbin/public.pem
export BT10_STOCK_ROOT="$work/root"
```

在构建副本的 [targets/buildROOTFS](../asuswrt/release/src-rt-5.04behnd.4916/targets/buildROOTFS) 中，找到 `mksquashfs_img` 函数。把下面三条命令放在检查 `BUILD_NAME` 为 BT10 且存在 `bt10-core` 的分支内，在生成排序文件前执行。这样可避免前面的二进制处理步骤改动补件。

```bash
install -m 755 "${BT10_STOCK_ROOT:?}/usr/sbin/dhd" "$TARGET_FS/usr/sbin/dhd" || exit 1
install -m 755 "$BT10_STOCK_ROOT/bin/FcStats.sh" "$TARGET_FS/bin/FcStats.sh" || exit 1
install -m 644 "$BT10_STOCK_ROOT/usr/sbin/public.pem" "$TARGET_FS/usr/sbin/public.pem" || exit 1
```

确认 `$profile/fs.install/usr/sbin/bt10-core` 已安装，并且内核、模块、设备树和引导程序都已构建，再在同一 Bash 会话中执行 `"$build/bt10-make" mk-strips buildimage`。应在[解包验收](testing.md#校验并解包固件)时逐一用 `cmp` 对照原件。仅发布 `$profile` 下以 `_nand_squashfs.pkgtb` 结尾的 BT10 文件，并附上对应的 `.sha256` 和验收报告。在镜像目录内运行 `sha256sum "$name" > "$name.sha256"`，其中 `name` 为不含路径的固件文件名。不要把带 `_loader` 的镜像用作管理页升级文件。

## 打包与验证范围

- `dnsmasq-install` 调用 [AdGuard Home 安装脚本](../asuswrt/release/src/router/adguardhome/install.sh)。可复用上面编译的 `BT10_AGH_BINARY`，未设置时会现场编译。上游预编译包仅供核验，缺少 BT10 的配置和 DHCP 保护。五个默认过滤订阅随配置安装，规则正文联网校时后下载到内存。
- [sing-box 安装脚本](../asuswrt/release/src/router/singbox/install.sh)校验归档并安装规则和许可证，移除暂存目录里的旧主程序。固件内置 `bt10-core`，首次联网校时后按[项目清单](https://cdn.jsdelivr.net/gh/rockey2020/ASUS-ZenWiFi-BT10-Boost@bt10-core/latest.json)下载 Linux ARMv7 稳定版。最低支持版本为 1.14.10，升级流程见[更新与存储](updates.md)。
- NAND 启动镜像包含 ATF、U-Boot、U-Boot 设备树、LZMA 内核和 96766、BT10 两份 Linux 设备树。[SquashFS 工具](../asuswrt/release/src-rt-5.04behnd.4916/hostTools/bt10-squashfs/)对 1 MiB 数据块比较多组 XZ 参数，包括 ARM BCJ 过滤，逐块选取最短结果。
- [地区规则打包脚本](../asuswrt/release/src/router/singbox/geo/stage.py)将 SRS v2 的 zlib 数据改用存储块，交给外层 XZ 压缩，并逐个比对解码后的内容。

## 内核与队列

本版采用 Linux 4.19.294。更换内核前需确认 Broadcom 无线驱动和 Tuxera 文件系统模块的兼容性。[机型配置](../asuswrt/release/src-rt/Makefile)为 BT10 编入 BBR 和 FQ，并将它们设为默认值。CUBIC 和 FQ-CoDel 也已编入。构建后从仓库根目录检查内核配置。

```bash
sh tools/check-bt10-bbr.sh "$sdk/kernel/linux-4.19/.config"
```

在实机上可将[检查脚本](../tools/check-bt10-bbr.sh)复制到路由器，无参数运行 `sh check-bt10-bbr.sh`，检查 `/proc/config.gz`、TCP 拥塞控制和默认队列。装有 `tc` 时还会列出接口队列。

BBR 作用于路由器本机发送的 TCP 连接，例如 sing-box 的 TCP 出站。普通 NAT 转发连接的拥塞控制由两端设备决定。UDP 和 QUIC 不使用内核 TCP BBR。华硕 QoS、多队列网卡、虚拟接口和硬件加速可能改变实际排队路径。

## 版本与来源

| 组件 | 本版来源与范围 |
| --- | --- |
| ASUSWRT 3.0.0.6.102_39437 | [华硕支持页](https://www.asus.com/supportonly/zenwifi%20bt10/helpdesk_download/) · [GPL 源码 ZIP](https://dlcdnets.asus.com/pub/ASUS/wireless/ZenWiFi%20BT10/GPL_BT10_300610239437.zip) |
| OpenSSL 1.1.1t | [ASUS 源码](../asuswrt/release/src/router/openssl-1.1/)保留原版本标识，采用 [Debian LTS DLA-4630-1](https://security-tracker.debian.org/tracker/DLA-4630-1) 的补丁，[回补 2026 年 6 月的安全修复](https://github.com/rockey2020/ASUS-ZenWiFi-BT10-Boost/commit/c59e50e2c257b0709b87b5a57dae60b4a719ae26b82bc01630ac59f339ed2524)。 |
| AdGuard Home v1.0.3 | [上游归档、BT10 修改与配置](../asuswrt/release/src/router/adguardhome/) · [默认订阅来源](../asuswrt/release/src/router/adguardhome/SOURCES.txt) |
| sing-box | [最低版本源码和二进制、下载校验机制](../asuswrt/release/src/router/singbox/SOURCES.md) · [本地二维码组件](../asuswrt/release/src/router/singbox/qr/SOURCES.md) |
| 地区分流 | [IP Geolocation by DB-IP](https://db-ip.com/)。asus-2026.10 使用 Country Lite 2026-12，包含 250 个地区代码。[当前源码快照](../asuswrt/release/src/router/singbox/geo/snapshot.json) · [转换方法](../asuswrt/release/src/router/singbox/geo/SOURCES.md) |
| 分流补强 | asus-2026.10 内置修订 3，包含 DustinWin 代理域名、中国大陆域名及 IP 和 Loyalsoldier 中国大陆 IP。[当前源码清单](../asuswrt/release/src/router/singbox/feeds/feeds.json) · [复现方法](../asuswrt/release/src/router/singbox/feeds/SOURCES.md) |

华硕 GPL 源码 ZIP 的 SHA-256 为 `549c01e23d3f7dc9e290bc9ab229e67214c5cd2f1bfdbc1f8c44a911b24b24c9`。前面提取补件使用的是另一个原厂升级 ZIP。

## 许可证

- [项目许可证](../LICENSE)为 MIT。华硕及第三方组件各自适用对应的许可条款，参见 [ASUSWRT 授权说明](../asuswrt/License)和各软件包的许可文件。
- AdGuard Home 使用 GPLv3。[过滤列表许可](../asuswrt/release/src/router/adguardhome/licenses/)按来源区分，StevenBlack 的部分数据有[署名和非商业使用要求](../asuswrt/release/src/router/adguardhome/licenses/StevenBlack-sources.txt)。
- [sing-box 授权说明](../asuswrt/release/src/router/singbox/LICENSE)注明 GPLv3 或更新版本，并对衍生作品使用名称或暗示关联作出限制。[二维码组件](../asuswrt/release/src/router/singbox/qr/LICENSES.txt)采用 MIT 许可。
- DB-IP 地区规则适用 [CC BY 4.0](../asuswrt/release/src/router/singbox/geo/NOTICE.txt)。[补强规则归属](../asuswrt/release/src/router/singbox/feeds/NOTICE.txt)分别为 DustinWin 的 GPLv3 和 Loyalsoldier 的 CC BY-SA 4.0。分发时应保留原始署名、许可和适用的源码说明。
