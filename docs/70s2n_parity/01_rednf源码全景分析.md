# `rednf`（DNF 台服 1031）源码全景技术审计报告

> **审计对象**：[`https://github.com/W1ththewind/rednf`](https://github.com/W1ththewind/rednf)（只读克隆于 `<LOCAL_WORKSPACE>\upstream`，HEAD 提交 `695a66627`，日期 `2026-10-20`）  
> **审计目标**：为本地 1:1 重建并复刻 `70s2n`（0725 客户端 + 服务端生态）提供 `rednf` 1031 源码的权威技术基准、构建依赖清单、子系统实现完整度评估与协议/数据接口索引。  
> **审计方法**：基于 `git ls-files` / `git cat-file` 直接读取 Git Blob 进行全量统计与源码级核验（**绕开 Windows NTFS 大小写冲突导致的覆盖失真**）。

---

## 0. 执行摘要（Executive Summary）

1. **工程本质（核心认知）**：`rednf` **并非**从零手写的简化模拟器，而是由 Loyie King / wangyilei 团队完成的 **DNF 台服 1031 原版全套 ELF 二进制的 C++ 源码级反编译与重建工程**（原名 `dnf_remake`）。其覆盖全部 **14 个 `df_*_r` 核心服务端守护进程**、**3 个 `secsvr` 安全守护进程**（`gunnersvr`/`zergsvr`/`secagent`）、**`tss_sdk` 安全动态库**（`libtss_sdk.so.1.0.394`）、**真实 `libGeoIP.so.1`**、**`libtss_shmfix.so`** 以及 Python 拍卖行经济机器人 `auction_bot` 与 Docker 一键编排。
2. **代码规模与成熟度**：
   - 仓库累计 **1,140 次提交**（`2026-03-16` ~ `2026-10-20`），包含 **36,902 个文件** + 1 个只读子模块 `.origin_1031`（`llnut/dnf` 清风 1031 运行时模板与初始 SQL），总计 **4,844,798 行代码**（212.84 MB）。扣除 vendored 三方库（Boost 1.48 / MySQL Connector/C 6.0.2 / `secsvr/third_party`）后，**自研重建业务源码达 ~124.3 万行**（其中 `df_game_r` 独占 19,817 文件、**746,161 行代码**）。
   - 在验证路线（`-Dremake_verify=ON`，GCC 4.x）下，14 个 `df_*_r` 产物与台服 1031 原版 ELF 逐函数对拍达到极高等价水位：`channel`/`community`/`coserver`/`manager`/`relay`/`auction`/`point` **7 个服务已达成 0 差异（100% identical）**；核心 `df_game_r` **36,090 / 36,478 个共同函数 identical（98.94%）**，剩余 348 件主要为 GCC 4.1→4.4 栈槽与 EH 块序差异，语义已基本闭合。
   - 在现代路线（`-Dremake_verify=OFF`，默认）下，**14/14 个 `df_*_r` 服务**可在现代 Linux 宿主 GCC（Debian 13 / Ubuntu 24.04，g++ 13+ `-m32`）下完整编译链接运行。
3. **关键发现与避坑红线**：
   - **Windows NTFS 大小写冲突（高危）**：仓库内存在 **68 组 / 136 个仅大小写不同的文件路径**（全部位于 `remake/source/DNFServer/GameServer/Game/`，如 `TaiwanQueries/Decrypt.inc` vs `decrypt.inc`、`TimerDispatcher/RegistNextTimer.inc` vs `registNextTimer.inc`）。在 Windows NTFS 上 checkout 会静默互相覆盖！**构建与二次开发必须在大小写敏感的 Linux 文件系统（WSL2 ext4 / Docker 容器）中进行**。
   - **32 位/64 位混构**：13 个 `df_*_r`、secsvr 三件套、`tss_sdk`、`libGeoIP.so.1`、`libtss_shmfix.so` 均为 **ELF32 i386 (`-m32`)**；**仅 `df_stun_r` 为 ELF64 x86_64 (`-m64`)**。
   - **现代路线仍依赖 CentOS 6 GCC 4.4.7**：即使在 `remake_verify=OFF` 模式下，三方静态库（`libmysqlclient.a`/`libyassl.a`/`libfreetype.a`）仍由 `toolchains/c6root`（GCC 4.4.7）编译；且必须设置 `-D_GLIBCXX_USE_CXX11_ABI=0` 以维持 `std::string=4B / vector=12B / map=24B` 的旧对象布局。
   - **唯一闭源厂商依赖极易剥离**：`df_game_r` 唯一链接的闭源厂商 `.so` 是 `libnxencryption.so`（来自 `.origin_1031`），经源码级检索**仅引用其 2 个符号**（`Encryption::Adler32` 与 `Encryption::EncodeDressStringWide`，仅用于 `NXCash/chargeCash.inc`），后续可轻松以开源实现替代。
   - **`secsvr` 文档与代码存在最新提交滞后**：最新提交 `695a66627`（2026-10-20）已在 `docker/Dockerfile` 中将运行时切换为重建版 `gunnersvr`/`zergsvr`/`secagent`，但根 `README.md` 与 `docs/从零构建与启动.md` 仍写着“运行时用原版”；且 `remake/secsvr/README.md` 明确提示 `zergsvr` 的 s6 端口探针仍待最终验收。
   - **默认开启诊断宏与反外挂旁路**：`cmake/game/CMakeLists.txt` 当前写死 `-DDNF_DIAG=1`（生产部署应关闭以防日志膨胀）；`GameMain.cpp` 在 `!remake_verify` 下默认禁用 `ProcessAntiBotInputWrapper` 轮询（需环境变量 `DNF_ANTIBOT=1` 开启），`Dispatchers.cpp` 默认旁路 `0x25d` DP 回调惩罚。

---

## 1. 仓库概况、技术栈与编译工具链审计

### 1.1 Git 历史、许可证与成熟度

| 维度 | 审计实测数据 | 说明 |
|---|---|---|
| **仓库地址** | `https://github.com/W1ththewind/rednf` | 同步自 `LoyieKing/rednf`，分支 `master` |
| **提交规模** | **1,140 commits**（`2026-03-16` ~ `2026-10-20`） | 活跃期 7 个月，迭代高度工程化 |
| **主要贡献者** | `wangyilei` (724)、`Loyie King` (412)、`dsh-agent` (4) | 含多泳道并行函数级对齐流水线注释 |
| **文件与代码量** | **36,902 files** + 1 submodule；**4,844,798 CODE LOC**（5,513,713 ALL LOC，212.84 MB） | 含 18,390 个 `.inc` 函数碎片文件 |
| **开源协议** | 原创部分 **CC BY-NC-SA 4.0**（严禁商用）；`.origin_1031`（`llnut/dnf`）为 MIT | 仅限学习与技术研究 |
| **外部子模块** | `.origin_1031` → `https://github.com/llnut/dnf` | 提供配置模板、`init_sql.tgz`、`Script.tgz`、`TeaEncrypt`、`libnxencryption.so`、`libtss_sdk.so` 原版参考 |

### 1.2 语言分布与平台约束

- **编程语言**：
  - 服务端主体：**C++**（验证路线 `gnu++0x` / `gnu++98`，现代路线 `gnu++14` + `-fpermissive` + `-D_GLIBCXX_USE_CXX11_ABI=0`）
  - 辅助库/三方库：**C99**（`libGeoIP.so.1`、`libtss_shmfix.so`、`openssl3_c6_shim.c`、`libmysqlclient`、`freetype`）
  - 构建/运维/工具：**CMake ≥ 3.10**（`secsvr` 需 ≥ 3.16）、**Bash**、**Python 3**（`auction_bot` 5,924 LOC、`tss_sdk/build_server.py`、`secsvr/tools`）、**SQL**（MySQL 5.7）
- **操作系统与 CPU 架构**：
  - **强绑定 Linux x86_64 宿主 + i386 32 位运行环境**。不可在 Windows MSVC 原生编译（重度依赖 `epoll`、POSIX `shm_open`、`/dev/shm`、`pthread`、`dlopen`、GCC `__attribute__((packed))`、i386 cdecl ABI 及 libstdc++ `ABI=0` 内存布局）。
  - **32 位 vs 64 位**：除 `df_stun_r` 为 **64 位 (`-m64`)** 外，其余 13 个 `df_*_r`、`gunnersvr`/`zergsvr`/`secagent`、`libtss_sdk.so.1.0.394`、`libGeoIP.so.1`、`libtss_shmfix.so` 均为 **32 位 (`-m32`)**。
- **文件系统大小写敏感硬要求（Windows NTFS 冲突明细）**：
  - 经 `git ls-files` 全量核查，仓库内共有 **68 组 / 136 个大小写碰撞文件**，全部位于 `remake/source/DNFServer/GameServer/Game/` 下：
    - `TimerDispatcher/`：18 组（`RegistNextTimer*.inc` vs `registNextTimer*.inc`、`RegistTimer.inc` vs `registTimer.inc`）
    - `APSystemOnlyOrig/`：10 组
    - `STMapScript/`：7 组（`Clear*.inc` vs `clear*.inc`）
    - `Game/` 根目录：3 组（含目录名 `APSystemOnlyOrig` vs `APsystemOnlyOrig`！）
    - `TaiwanQueries/`：3 组（`Decrypt.inc` [`COpensslRSA::Decrypt`] vs `decrypt.inc` [`AuthGarenaToken::decrypt`]、`Init.inc` vs `init.inc`、`Init_1.inc` vs `init_1.inc`）
    - 其余分布在 `CCeraShopGoods`(2)、`CUser`(2)、`GameMain`(2)、`GlobalData`(2)、`ScriptDepsA`(2) 及 `CDungeon`/`CParty`/`CTradeSpace`/`STEquipmentScript`/`STMonsterScript`/`STSkillScript` 等 16 个目录（各 1 组）。
  - **结论**：Windows 下只能在 WSL2 原生 ext4 文件系统（如 `~/rednf_work`）或 Docker 镜像内执行 `git clone` 与构建，**切勿直接把 Windows NTFS 挂载目录 `/mnt/c/...` 当作编译源码树**！

### 1.3 双构建路线对比（`remake_verify=OFF` vs `ON`）

构建唯一入口位于 `remake/source/CMakeLists.txt`（通过 `ExternalProject_Add` 逐服务驱动 `remake/source/cmake/<svc>/CMakeLists.txt`）：

| 维度 | 现代路线 `-Dremake_verify=OFF`（**默认，70s2n 复刻推荐**） | 验证路线 `-Dremake_verify=ON` |
|---|---|---|
| **主编译器** | 宿主现代 GCC（Debian 13 / Ubuntu 24.04 `g++ 13.3+`） | CentOS 5/6 GCC 4.1.2 / 4.4.4 / 4.4.6 / 4.4.7 混合逐 TU 路由 |
| **关键编译标志** | `-m32 -O0 -std=gnu++14 -fpermissive -w -Dremake_verify=0 -D_GLIBCXX_USE_CXX11_ABI=0 -include remake_verify_off.h` | `-m32 -O0 -fno-enforce-eh-specs -nostdinc -std=gnu++0x -Dremake_verify=1` + 显式 `-isystem` 历史头集 |
| **链接标志** | `-m32 -Wl,--no-as-needed`（支持 `-DDNF_ASAN=ON` 内存检测） | `dnf_game_link.sh` / `link_dbmw.sh` + 静态旧 `libstdc++.a`/`libgcc.a` |
| **compat 兼容层** | 编译期内联 `remake_verify_off.h` + `dnf_shm_compat.h` + `dnf_compat_stat.cpp`（提供 `__xstat*` 强符号与 `shm_open`/`mkdir` 扁平化） | 不注入（保持原版符号形态） |
| **运行库要求** | 宿主 i386 运行库（**GLIBC ≥ 2.38**，不可放入 CentOS 7） | CentOS 6/7 兼容（GLIBC ≤ 2.12） |
| **可维护性/二开** | 支持现代调试（GDB/ASan）、自由增加 70s2n 适配代码（放 `#if !remake_verify` 内） | 专用于和原版 1031 ELF 逐字节核账 |

### 1.4 第三方库与外部依赖全景表

| 依赖项 | 版本 / 形态 | 获取与构建方式 | 使用者 | 备注 / 风险 |
|---|---|---|---|---|
| **Boost** | **1.48.0**（header-only，8,945 文件） | 已 vendor 于 `remake/source/Library3rd/Boost/` | `game` 等 | 配合 `-DBOOST_DISABLE_ASSERTS` |
| **MySQL Connector/C** | **6.0.2**（静态库 `libmysqlclient.a`） | 已 vendor 于 `remake/source/Library3rd/MySQL/`，`cmake/third_party` 用 **`c6root` GCC 4.4.7** 编译 | `game`, `manager`, `dbmw`, `bridge`, `auction`, `point` | 内含旧版 zlib；`game` 需 `--whole-archive` + `--allow-multiple-definition` |
| **yaSSL / TaoCrypt** | MySQL 6.0.2 内置（`libyassl.a`） | `cmake/third_party` 用 **`c6root` GCC 4.4.7** 编译 | `game` | 必须链接在 `libcrypto.a` **之后**，避免覆盖 OpenSSL RSA/BN 符号 |
| **OpenSSL `libcrypto.a`** | Debian 13 `libssl-dev:i386`（OpenSSL 3）+ `openssl3_c6_shim.o` | `toolchains/bootstrap.sh` 从本机 `/usr/lib/i386-linux-gnu/libcrypto.a` 或 `apt-get download` 提取 | `game`（`AuthGarenaToken::decrypt` RSA 公钥解密） | 曾用手写 `LibCryptoStatic.cpp` 替身导致登录 SIGSEGV，现已改真库静态链入 |
| **FreeType** | **2.4.8**（静态库 `libfreetype.a`） | `cmake/third_party` 自动从 GitHub 下载源码，裁剪 7 模块（tt/sfnt/smooth/raster，关 zlib），**`c6root` 编译** | `game`（`CaptchaGen` / `Secu_GoblinPadImage`） | 离线构建需预先缓存 `toolchains/freetype32/src/freetype-VER-2-4-8.tar.gz` |
| **zlib 32-bit** | **1.2.3**（CentOS 5.11 `libz.a`） | `toolchains/bootstrap.sh` 从 CentOS Vault 下载 RPM 解包 | `game`, `channel`, `bridge`, `auction`, `point` | 现代路线若改造可换宿主 `zlib1g-dev:i386` |
| **libGeoIP.so.1** | MaxMind Legacy Country 自研 C99 实现 | `source/toolchain/geoip/geoip_country.c` 纯源码构建 | `game`（`RestrictGeolocation` 地区限制） | 运行期需 `/usr/share/GeoIP/GeoIP.dat`（Debian 包 `geoip-database`） |
| **libnxencryption.so** | **闭源厂商 32 位 `.so`** | `bootstrap.sh` 从 `.origin_1031/.../neople/game/` 复制 | `game`（仅 `NXCash/chargeCash.inc`） | **仅引用 2 个符号**：`Encryption::Adler32` 与 `Encryption::EncodeDressStringWide`，可轻易开源重写 |
| **libtss_sdk.so.1.0.394** | 游戏服进程内安全 SDK（`dlopen("./libantisvrimport.so")`） | 原版来自 `.origin_1031`；源码已在 `remake/secsvr/tss_sdk/` 完整重建（228 TU，`build_server.py` 需 `c5root` GCC 4.1.2） | `game` | 70s2n 若不启用腾讯 TSS/DP，可大幅简化或置空适配器 |
| **libtss_shmfix.so** | 自研 53 行 C 垫片（`remake/runtime/libtss_shmfix.c`） | `gcc -m32 -O2 -shared -fPIC ... -ldl` | `LD_PRELOAD` 给 `game` 及 `secsvr` 三件套 | 将 `shm_open("sec/tss_sdk_bus_N")` 扁平化为 `/sec_tss_sdk_bus_N` 绕过新版 glibc `EINVAL` |
| **rapidxml / mysql-5.0.92** | rapidxml 1.13 + MySQL 5.0.92 | vendor 于 `remake/secsvr/third_party/` | `secsvr` 三件套 | 仅 `secsvr` 编译期使用 |
| **tinyxml / flex** | TinyXML + Flex 2.5.35 | 内嵌于 `ServerCommon/` 与 `Game/FlexLexerEngine.cpp` | 全服务配置 XML / PVF 脚本词法分析 | 无外部依赖 |
| **dnf-gate-server** | Rust 登录网关 (`0.2.1`) | `docker/Dockerfile` 下载 `llnut/dnf-login` 发布包 | 登录器 HTTP:5505 鉴权签发 RSA Token | 与 70s2n 登录器方案需按 `@protocol-analyst` 结论替换/兼容 |

> **关键构建注意点（供 `@infra-verifier`）**：宿主机直接构建最少需安装 `cmake make g++ g++-multilib gcc-multilib rpm2cpio cpio curl python3 libssl-dev:i386 xz-utils`，并执行 `bash toolchains/bootstrap.sh`（国内建议设 `DNF_MIRROR=https://mirrors.tuna.tsinghua.edu.cn/centos-vault`）。若走现代路线且想彻底摆脱 CentOS Vault RPM 下载，仅需把 `cmake/third_party` 里的 `mysqlclient`/`yassl`/`freetype` 改为宿主 `gcc -m32`/`g++ -m32 -D_GLIBCXX_USE_CXX11_ABI=0` 并用宿主 `zlib1g-dev:i386`。

---

## 2. 服务端整体架构与模块全景图

### 2.1 进程拓扑与端口映射

`rednf` 完整还原了 DNF 台服 1031 的**多守护进程微服务架构**（14 个 `df_*_r` + 3 个 `secsvr` + 1 个外部登录网关 + MySQL 5.7）：

```mermaid
flowchart TB
    Client["客户端 (DNF.exe + 登录器)"]
    Gate["dnf-gate-server<br/>TCP 5505 (HTTP/RSA签发)"]
    Channel["df_channel_r<br/>TCP/UDP 7001 (频道列表)"]
    Bridge["df_bridge_r<br/>TCP/UDP 7000 (频道桥接/DB)"]
    Relay["df_relay_r<br/>TCP/UDP 7200 (P2P中继)"]
    Community["df_community_r<br/>TCP/UDP 7300 (好友/聊天)"]
    Stun["df_stun_r (64-bit)<br/>UDP 2311-2313 (NAT穿透)"]
    Game["df_game_r (多频道实例)<br/>TCP 300xx / UDP 310xx<br/>内载 libtss_sdk + libGeoIP"]

    Monitor["df_monitor_r<br/>跨频道状态/公告/上线同步"]
    Manager["df_manager_r<br/>GM运维管理/远控"]
    Guild["df_guild_r<br/>公会/公会战/领地"]
    Auction["df_auction_r<br/>金币拍卖行"]
    Point["df_point_r<br/>点券/代币拍卖行"]
    Statics["df_statics_r<br/>数据统计/日志汇总"]
    COServer["df_coserver_r<br/>协同/跨服协调"]
    DBMW["df_dbmw_r x3<br/>(dbmw_mnt / dbmw_guild / dbmw_stat)"]

    SecAgent["secagent<br/>(/dev/shm/sec_tss_sdk_bus_N)"]
    Zerg["zergsvr (TCP 9000)"]
    Gunner["gunnersvr"]
    MySQL[("MySQL 5.7<br/>16+ 数据库 / latin1-UTF8 约定")]
    Bot["auction_bot (可选 Python)<br/>Web :8088 / owner=-114514"]

    Client -- "登录签发Token" --> Gate
    Client -- "选频道" --> Channel
    Channel <--> Bridge
    Client -- "游戏主连接/P2P" --> Game
    Client <--> Relay
    Client <--> Community
    Client <--> Stun

    Game <--> Monitor & Guild & Statics & COServer & Community & Auction & Point
    Monitor <--> Manager & Guild & Statics & DBMW
    Guild <--> DBMW
    Statics <--> DBMW
    Game <-- "SHM IPC 8GB" --> SecAgent
    SecAgent <--> Zerg & Gunner

    Gate & Bridge & Game & Manager & DBMW & Auction & Point & Bot --> MySQL
```

### 2.2 全部 14 个 `df_*_r` 服务 + 安全/辅助组件全景表

> 下表代码量由 `git cat-file` 直接统计，**不包含** vendored 三方库（Boost 1,657,357 LOC / MySQL 295,567 LOC / `secsvr/third_party` 1,648,564 LOC）。验证路线 identical 数据取自 `docs/df_binaries_identical.md`（2026-09-17 复测）。

| 服务/组件 | 二进制 / 产物 | 源码路径 | 文件数 | 编译 TU | 代码 LOC | 架构 | 脚本编码 | 端口 / 协议 | 职责 | 验证路线 identical 水位 |
|---|---|---|---:|---:|---:|:---:|:---:|---|---|---|
| **Game** | `df_game_r` | `DNFServer/GameServer/Game` | 19,817 | ~800+ | **746,161** | 32-bit | **GBK** | TCP `300xx` / UDP `310xx` | 核心游戏世界/城镇/背包/商城/技能/副本/任务/交易/邮件/GM | **98.94%**（36,090/36,478；非 id 348） |
| **Monitor** | `df_monitor_r` | `DNFServer/GameServer/Monitor` | 139 | 79 | **40,750** | 32-bit | BIG5 | 内部 TCP/UDP (`30303` 等) | 全区在线用户索引、跨频道通知、好友/黑名单、喇叭、活动广播 | 2,054/2,289（非 id 50） |
| **Guild** | `df_guild_r` | `DNFServer/GameServer/Guild` | 123 | 69 | **30,028** | 32-bit | **GBK** | 内部 TCP/UDP (`30403` 等) | 公会成员/等级/资金/仓库/公会战/势力战 | 1,897/2,116（非 id 33） |
| **Auction** | `df_auction_r` | `DNFServer/GameServer/ServerLab/Auction` | 49 (+ServerLib) | 73 | **24,480** (含 ServerLib) | 32-bit | **GBK** | 内部 TCP (`30803` 等) | 金币拍卖行（上架/搜索/竞拍/一口价/过期/邮件结算） | **100%**（1,210/1,210，0 非 id） |
| **Point** | `df_point_r` | 与 Auction 同源（不同编译宏/配置） | 同上 | 73 | 同上 | 32-bit | **GBK** | 内部 TCP | 点券/代币拍卖行（同 Auction 引擎） | **100%**（1,210/1,210，0 非 id） |
| **DBMW** | `df_dbmw_r` (×3) | `DNFServer/GameServer/DBMW` | 110 | 96 | **23,532** | 32-bit | BIG5 | 内部 TCP | DB 中间件，部署 3 实例：`dbmw_mnt` / `dbmw_guild` / `dbmw_stat` | 1,388/1,611（非 id 36） |
| **Statics** | `df_statics_r` | `DNFServer/GameServer/Statics` | 75 | 44 | **10,915** | 32-bit | BIG5 | 内部 TCP/UDP (`30503` 等) | 魔盒/副本/血之地下城/客户端硬件与延迟统计 | 1,148/1,336（非 id 3） |
| **Channel** | `df_channel_r` | `ChannelOld/DNFChannelServer` | 68 | 32 | **8,334** | 32-bit | BIG5 | TCP/UDP **7001** | 客户端大区/频道列表下发、脚本版本校验（Rijndael 加密） | **100%**（640/640，0 非 id） |
| **Bridge** | `df_bridge_r` | `ChannelOld/DNFChannelBridge` | 58 | 59 | **6,928** | 32-bit | BIG5 | TCP/UDP **7000** | 聚合各频道在线人数与脚本数据，向 Channel 与 DB 同步 | 95.4%（543/569；AE 下 0 差异） |
| **Manager** | `df_manager_r` | `DNFServer/GameServer/Manager` | 75 | 79 | **6,661** | 32-bit | BIG5 | 内部 TCP | GM 工具接入、服务器管控、停服/踢人指令下发 | **100%**（600/600，0 非 id） |
| **Relay** | `df_relay_r` | `DNFServer/GameServer/Relay` | 57 | 29 | **5,856** | 32-bit | BIG5 | TCP/UDP **7200** | 组队/PK 无法 P2P 直连时的 UDP 战斗包转发中继 | **100%**（475/475，0 非 id） |
| **COServer** | `df_coserver_r` | `DNFServer/GameServer/COServer` | 52 | 32 | **3,828** | 32-bit | BIG5 | 内部 TCP (`30703` 等) | 协同服务（跨频道/全局协调消息路由） | **100%**（343/343，0 非 id） |
| **Community** | `df_community_r` | `Community` | 34 | 23 | **3,102** | 32-bit | BIG5 | TCP/UDP **7300** | 好友列表、私聊、在线状态社区服 | **100%**（278/278，0 非 id） |
| **Stun** | `df_stun_r` | `DNFServer/StunServer` | 8 | 3 | **787** | **64-bit** | — | UDP **2311–2313** | 经典 RFC3489 STUN 服务器，探测客户端 NAT 类型与公网映射 | AE 下 **0 差异**（17/20） |
| **公共库** | 静态编译进各服务 | `ServerCommon` / `shared` / `Library` / `DNFShared` | 302 | — | **18,391** | 32-bit | — | — | 日志、XML、编码转换、215 个跨服包结构 `Packet_*.h`、道具颜色/基础结构 | — |
| **secsvr 三件套** | `gunnersvr` / `zergsvr` / `secagent` | `remake/secsvr/source/{gunnersvr,zergsvr,secagent}` + `tencrypt_new` | 1,540 | 336+58 | **216,646** | 32-bit | — | TCP 9000 + SHM | 腾讯 TSS 安全平台后端（AntiBot/DP 策略/账单/TenCrypt） | `gunnersvr`/`secagent` 已 live 通过；`zergsvr` 端口探针待验收 |
| **TSS SDK** | `libtss_sdk.so.1.0.394` | `remake/secsvr/tss_sdk` | 335 | 228 | **74,984** | 32-bit | — | 进程内 `dlopen` | 游戏服内置安全 SDK（DP 动态虚拟机协议、AntiBot、SafeMode、Captcha、UIC 脏词） | 228/228 TU 构建无未解析符号 |
| **辅助工具** | `libGeoIP.so.1` / `libtss_shmfix.so` / `auction_bot` | `source/toolchain/geoip`, `remake/runtime`, `auction_bot` | 40+ | — | **~6,200** | 32-bit / Py3 | — | Web `:8088` | GeoIP 真实实现、shm 名兼容垫片、拍卖行模拟机器人 | 完整可用 |

### 2.3 源码组织模式与 `df_game_r` 线程并发模型

- **「部件包含式」代码布局（关键阅读须知）**：为精确复现原版 1031 的编译单元（TU）边界与全局初始化顺序（`_GLOBAL__I_*`），`remake/source/DNFServer/GameServer/Game/` 采用了独特的聚合架构——每个 `.cpp` 保留顶部 `#include`、类型/全局数据定义与编译路由，而每个函数体拆为独立的 `ClassName/<Method>.inc`（共 **18,390 个 `.inc`**），由 `.cpp` 按原版顺序 `#include`。**注意**：修改 `.inc` 的 `#include` 顺序会影响 `remake_verify=ON` 下的 codegen，但对 `remake_verify=OFF` 语义无影响。
- **`df_game_r` 8 线程 + MainLoop 并发模型**（源码实证：`GameMain/create_thread_1.inc`）：
  1. `s_accept_thr`：TCP Accept 监听线程，接入玩家连接并调用 `CUser::InitOnAccept` 下发初始密钥/握手包。
  2. `s_net_thr`：`EpollHandler` 非阻塞网络 I/O 线程，负责 `CUser::Parsing`（拆包、序列校验、解密、CRC）并将业务包投入消息队列。
  3. `s_dispatch_thr`：单线程核心业务分发器（无锁操作游戏世界核心状态），消费 `PacketDispatcher`（C→S 428 槽）、`InterDispatcher`（内部/DB 回包 313 槽）与 `TimerDispatcher`（定时器 163 槽）。
  4. `s_db_thr`：主异步数据库线程，消费 `DBTask`（337 个 DB Handler）写入 `taiwan_cain` / `d_taiwan` 等核心库，执行完投递结果回 `InterDispatcher`。
  5. `s_db_thr_for_logDB`：日志库专用异步 DB 线程，专写 `taiwan_cain_log`，隔离统计写入对主玩法的延迟。
  6. `s_udp_thr`：UDP 线程，处理玩家 P2P 地址交换及与 Monitor/Guild/Statics/Hades 的 UDP 通信。
  7. `s_monitor_tcp_thr`：跨服 TCP 代理线程，维持与 Monitor / Guild / Statics / Community / Hades / DoubleConnCheck 的长连接与 `CDispatchServerPacket`（193 个跨服 opcode）路由。
  8. `exchange_server` 线程（非整合 PvP 频道启动）：对接拍卖行 `df_auction_r` / `df_point_r` 协议会话。
  9. **主线程 `MainLoop()`**：负责周期状态日志、信号捕获（**`SIGTERM` 触发全体在线角色存档后再退出**，严禁 `kill -9`）以及 `ProcessAntiBotInputWrapper`（`!remake_verify` 下默认关闭，设 `DNF_ANTIBOT=1` 开启）。

---

## 3. 十大子系统实现完整度矩阵与源码级深度剖析

### 3.1 总览完整度矩阵（Implemented vs Partial vs Stub/TODO）

> 经全仓 `TODO`/`FIXME`/`STUB`/`not implemented` 扫描：非三方业务代码中 `FIXME=0`、`UNIMPL=0`；`TODO` 仅 73 处（主要集中在 `DNFChannelBridge` 未使用的底层封装如 `Exception.cpp`/`ThreadLock.cpp`，而 `df_bridge_r` 本身 95.4% identical、可正常运行）；`not implemented` 仅 2 处位于 `PackSet` 散文件模式分支（`ENTRY_FILE`，实际始终走 `ENTRY_PACK` 读取 `Script.pvf`）。

| # | 子系统 | 完成度评级 | 核心实现模块/文件 | 已知缺陷 / `#if !remake_verify` 差异 / 面向 70s2n 重点关注 |
|---|---|---:|---|---|
| **1** | **网络层（TCP/UDP/加解密/分发）** | **完整实现 (100%)** | `CNetwork`, `EpollHandler`, `CUdpHandler`, `PacketBuf`, `Cipher`(14算法), `Encryption`, `ChecksumCrypto`, `PacketDispatcher`(428), `InterDispatcher`(313), `TimerDispatcher`(163), `CDispatchServerPacket`(193) | 完整 13B C→S / 15B S→C / 11B Channel / 10B 跨服头；`!remake_verify` 下默认开启 `-DDNF_DIAG=1` 打印包十六进制日志（上线前应置 `0`） |
| **2** | **鉴权/登录/频道/桥接/选角建删** | **完整实现 (100%)** | `df_channel_r`, `df_bridge_r`, `DisPatcher_Login`, `TaiwanAuth`(`AuthGarenaToken`), `DB_Login`, `DB_LoadCharac`, `DB_CreateCharac`, `DB_DeleteCharac`, `Inter_SelectCharac` | 1031 强制校验 `versionMajor==8` + `ServerParameter.m_358` + Garena RSA-2048 Base64 Token；**对接 70s2n 0725 客户端与登录器时为首要改造点** |
| **3** | **PVF 加载器与脚本引擎** | **完整实现 (99%)** | `PackSet`(`g_AdditionalKey=0x81a79011`), `DNFLexCore`, `CompiledDNFLexCore`, `RDARScriptStringManager`, `CDataManager::init`(147项脚本), `ST*Script` 全家桶 | `ENTRY_FILE` 非打包散文件读法为 `not implemented`（仅用 `Script.pvf`）；`df_game_r` 脚本编码宏硬编码为 **GBK**（`initCodePage.inc`）；已原生支持 `Etc/NewCashShop.etc` |
| **4** | **数据库层（MySQL/DBMW/存储过程）** | **完整实现 (100%)** | `MySQL.cpp`(Connector/C 6.0.2), `DBMgr`, `DBTask`(337项), `df_dbmw_r`(×3), `TaiwanQueries`, `TaiwanCash`, `docker/mysql/initdb/remake-extra.sql.in` | 覆盖 `db_type 1..15` 共 16+ 库、9 个 `usp_*` 存储过程、53 张反推补齐表、6 类按日期分表脚本；全库遵循「UTF-8 字节按 `latin1` 连接存取」约定 |
| **5** | **城镇同步/移动/聊天/组队/交易/摆摊** | **完整实现 (100%)** | `Village`, `Area`, `GameWorld`, `CParty`, `QuickParty`, `CTradeSpace`, `CPrivateStoreMgr`, `CChattingEmoticonList`, `SlangFilter`, `df_relay_r`, `df_community_r`, `df_stun_r` | 城镇分区广播、P2P 组队联机与 Relay 中继、当面交易、个人摆摊商店、脏词过滤完整复原 |
| **6** | **背包/装备/时装/宠物/称号/强化/增幅/附魔/徽章** | **完整实现 (100%)** | `CInventory`, `Inven_Item`(0x3d), `CAccountCargo`, `CCargo`, `AvatarItem`/`CCompoundAvatar`/`AvatarRecharge*`, `CCreatureMgr`/`CArtifact`, `CTitleBook`, `CItemUpgrade`/`_Separate`, `CItemAmplifier`, `ExpertJobOnlyEnchanter`, `EmblemCompoundServer`, `RandomOption` | 含假紫随机属性、强化/锻造(独立攻击)、异界气息增幅、附魔、徽章合成/打孔、时装合成/染色、账号金库、装备锁全套逻辑 |
| **7** | **商城/计费/NPC商店/邮箱** | **完整实现 (100%)** | `CCeraShopGoods`(`Etc/NewCashShop.etc`), `CeraShop`, `CCeraShop_Special`, `TaiwanCash`(`usp_*`), `NXCash`, `CItemShop`, `CSecretShop`, `VendingMachine`, `CMailBox`, `DB_MailBox_*` | 商城同时加载 `Etc/NewCashShop.etc` 与 `CashShop/*.shp`；点券扣费通过 `taiwan_billing` 的 `usp_purchase` 等存储过程完成；`NXCash::chargeCash` 依赖 `libnxencryption.so` |
| **8** | **技能树/SP/TP/Buff/伤害校验** | **完整实现 (100%)** | `CSkill`(0x19c), `SkillSlot`, `ComboSkill`, `SkillChanger`, `STSkillScript`, `BuffInfo`, `EffectData`, `CGlobalEffectManager`, `CHackLog_OverDamage`, `HackLog_InvalidUsingSkill` | **遵循 DNF 客户端权威战斗架构**：技能释放与实时伤害在客户端 P2P 结算，服务端权威负责技能学习/SP/TP/洗点/技能栏持久化、Buff 状态同步及超伤/非法技能反外挂阈值检测 |
| **9** | **地下城全生命周期（含深渊/高塔/异界/远古/PvP）** | **完整实现 (100%)** | `CDungeon`, `CBattle_Field`, `CMap`, `CMonster`, `CItemGenerator`/`MonsterIndependentDrop`, `CClearReward`, `HellParty`, `CDeathTower`, `TowerOfDespairMgr`, `CBossTower`, `advancealtar_*`, `CBloodDungeon*`, `Etc/chronicle.etc`, `PvP_Room`/`CFairMatch` | 进图/切房/刷怪/击杀/独立掉落/深渊派对/翻牌/疲劳消耗/死塔/绝望之塔/无尽祭坛/血之地下城/远古/异界(Chronicle+Dimension)/PK 场全量实现 |
| **10** | **公会/拍卖行/GM命令/反外挂/扩展性** | **核心完整 / secsvr 部分验收中** | `df_guild_r`, `CGuildAgitManager`, `df_auction_r`/`df_point_r` + `auction_bot`, `GmRegister`(80+7)+`DebugCommand`(29), `tss_sdk`+`secsvr`+`CHades`, `#if !remake_verify` | 拍卖行含中文名 13B 修复与机器人黑洞 MOD (`-114514`)；**`secsvr` 中 `zergsvr` 探针待验收**；无原版 `libmyth.so` 类二进制插件加载器，但**源码级扩展远优于二进制 Hook** |

---

### 3.2 各子系统源码级技术剖析

#### （1）网络层：包头、分帧、加密、压缩与五大分发器

1. **四套独立协议帧头（切勿混淆）**：
   - **客户端 → 游戏服（C→S，13 字节 `struct _header`，`CUser.h:1051` + `W7_UserOnlyC/Parsing.inc`）**：
     ```text
     +0x00 (u8)  m_class     // ENUM_PACKETCLASS (0=NOTI, 1=CMD)
     +0x01 (u16) m_id        // opcode (0..0x25d)
     +0x03 (u16) m_size      // 包总长 (合法范围 13..0x578=1400B；Parsing中按u32读+0x03)
     +0x05 (u16) m_field05   // 保留/标志
     +0x07 (u32) m_checksum  // 1字节折叠校验或CRC32(_NS_PI_2ND_MakeChecksumTo1Byte2)
     +0x0b (u16) m_seq       // 客户端递增包序号（CPacketVerifier::UpdatePacket 校验）
     +0x0d ...               // payload（若 m_id != 0x25c 则经 G_Cipher()->Decrypt 解密）
     ```
   - **游戏服 → 客户端（S→C，15 字节 `PacketBuf`，`PacketBuf.h` + `PacketBuf/{put_header,finalize,encrypt_packet,compress_packet}.inc`）**：
     ```text
     +0x00 (u8)  packetClass // 0=NOTI, 1=CMD
     +0x01 (u16) packetId    // opcode
     +0x03 (u32) totalLen    // 总长度（支持大小端 m_byte_encoding，默认0小端；缓冲上限 95000B）
     +0x07 (u32) crc1        // Encryption::crc32N(压缩前 payload)
     +0x0b (u32) crc2        // Encryption::crc32N(压缩后 payload)
     +0x0f ...               // payload（可选 zlib compress() → G_Cipher()->Encrypt()；若命中 TSS 下行保护表则在 CUser::AntibotSend 外包 0x231）
     ```
   - **客户端 ↔ 频道服/桥接服（11 字节 `tagPacketHeader`，`ChannelOld/DNFChannelServer/ChannelServiceApp.h:63`）**：
     `classification(1B) + msg_no(1B) + sLength(4B) + check_sum(4B) + ack(1B)`，业务载荷使用 `CRijndael`（AES-256 变体，32B key / 16B block）加密。
   - **游戏服 ↔ 内部微服务 / Hades（10 字节 `PacketHeader`，`shared/packet/include/PacketHeader.h`）**：
     `packetId(u16) + packetSize(u16) + reversed1(u16) + m_connNo(u32)`，共定义 215 个跨服包头文件（`shared/packet/include/Packet_*.h`）。

2. **多算法加密体系**：
   - **`Cipher`（14 组对称分组算法，`Cipher.h` / `CNCrypto.cpp`）**：按 `packetId % 14` 选择密码图：`Shift(0)`, `Rijndael(1)`, `Blowfish(2)`, `RC6(3)`, `Twofish(4)`, `TEA(5)`, `Kasumi(6)`, `XTEA(7)`, `Noekeon(8)`, `Khazad(9)`, `CAST5(10)`, `Skipjack(11)`, `MULTI2(12)`, `Anubis(13)`。启动时由 `InitCipherKeyString()` 生成随机总密钥，客户端连入时经 `CUser::InitOnAccept` 下发初始握手密钥包（`packetClass=0, id=1` 明文不加密）。
   - **`Encryption` / `SimpleEncryption` / `CTEA` / `CBlowFish` / `ChecksumCrypto`**：提供流式位旋转+XOR 加密（种子默认 `0x04453eb5`）、CRC32 表校验、DB 密码 TEA 加密（`db_connect.db_passwd`）及 AES/SHA/DES 族校验。

3. **五大核心分发器精确容量（源码实测）**：
   - `PacketDispatcher`（C→S 业务包）：**428 个已注册 Handler**（槽位 `0..0x25d`，包名表 `g_szCmdPacketName[607]` / `g_szNotiPacketName[563]` 位于 `PacketNameTables.cpp`）。
   - `InterDispatcher`（内部/跨线程/DB回包信号）：**313 个已注册 Handler**（槽位 `1..0x352`，信号名表 `NAMES[852]`）。
   - `TimerDispatcher`（定时任务）：**163 个已注册 Handler**（槽位 `0..174`）。
   - `DBTask::RegistDispatcher`（异步 DB 操作）：**337 个已注册 Handler**（槽位 `3..0x352`）。
   - `CDispatchServerPacket::dispatchPacket`（跨服 TCP 包）：**193 个 switch 分支**（opcode 范围 `0x0..0x27ff`，另含独立 `dispatchAuctionPacket` / `dispatchPointPacket`）。

---

#### （2）鉴权、登录、频道、桥接与选角建删

- **频道发现链路**：客户端连接 `df_channel_r`（`7001`）请求大区/频道列表（`tagCS_GET_GC_INFO` / `tagSC_GET_GC_INFO` 等）；`df_channel_r` 从 `df_bridge_r`（`7000`）拉取实时人数与 IP/端口（来源 `MONITOR_PUBLIC_IP` 与 `d_channel_<db>`），再引导客户端直连目标 `df_game_r`（如 `30011`）。
- **游戏服登录包（`DisPatcher_Login::dispatch_sig`，opcode `1`，`DisPatcherCore/dispatch_sig_1.inc`）完整解析序列**：
  1. 校验用户状态 `m_chState == 1` 与工会战频道开关。
  2. 读取 `patchTime(u32)`（校验 `<= 0xe10` 即 3600 秒）→ `tokenLen(u32)` → `garenaToken` 字符串（上限 `0x801` 字节）。
  3. **`Taiwan::AuthGarenaToken::decrypt`（`TaiwanQueries/decrypt.inc` + `Decrypt.inc`）**：对 Token 执行 Base64 解码 → 使用启动时加载的 `publickey.pem`（OpenSSL `PEM_read_bio_RSA_PUBKEY`）逐块调用 `RSA_public_decrypt(..., RSA_PKCS1_PADDING)` → 解析 ≤ `0x68` 字节的 `GarenaAuthData`（提取 `uid`, `uname`, `timestamp`, `gcaType`, `goldMemberType`, `mobileAuth`）。
  4. 读取 `userIdLen/userId(0x18)` → `field2d(0x84)` → `loginType(u8 ∈ {0,1,2})` → **`versionMajor(u32)`（硬编码校验 `== 8`）** → 8 字节加密密码（经 `Dispatcher_MouseRegister::decryptPassword` 解密与合法性校验）→ **`version(u32)`（校验 `== G_CDataManager()->m_serverParameter.m_358`）** → `rentField(u32)` → `serverGroup(i16)` → `localIp(i32)` → `logInOutState(u8)`。
  5. 投递信号 `0x3` (`SIG_LOGIN_DATA`, `0x4358` 字节) 至 `DB_Login`（异步校验账号、`usp_create_account`、加载角色列表），再经 `InterDispatcher/dispatch_sig_2.inc` 调用 `CUser::SetCharacInfo` 回发角色列表。
- **选角 / 建角 / 删角**：
  - `DisPatcher_SelectCharac` (4) → `DB_LoadCharac` (7) + `DB_LoadInventory` (8) + `DB_LoadQuest` (10) + `DB_RequestCharacSkillInfo` → `Inter_SelectCharac`。
  - `DisPatcher_CreateCharac` (5) → `DB_CreateCharac` (4) + `ARAD::DATABASE::CREATE_QUERY::arad_sp_create_character*`（注意：`arad_sp_*` 均为 **C++ 函数名**，直接拼装 `INSERT INTO charac_info` 等 SQL，非 MySQL 存储过程）。
  - `DisPatcher_DeleteCharac` (6) → `DB_DeleteCharac` (5)（清理角色、配置、活动标志与公会绑定）。

---

#### （3）PVF 加载器（`Script.pvf`）与脚本编码机制

- **二进制打包解析（`PackSet.cpp` / `PackSet/{open,get_content}.inc`）**：
  - 完整复原 Nexon FilePack 格式：`tag` 字符串 → `m_revision(4B)` → `idxHdrSize(4B)` → `idxHdrCrc(4B)` → `idxHdrKey(4B, 兼文件条目数)` → 读取索引表并调用 `_decrypt_N_crc32` 解密校验 → 遍历 `IndexEntry` 加载内容（非 `PACK_LOAD_FULL` 模式跳过 `.ani` 以节省内存）。
  - **加密常量（源码实证）**：`XOR_KEY = 0`（`PackSet.cpp`），**`g_AdditionalKey = 0x81a79011u`**（`PackSet.cpp:41`，与标准台服/国服 70 版 PVF 密钥一致）。
- **双模式脚本词法引擎**：
  - `CompiledDNFLexCore`：解析 `Script.pvf` 内的**二进制编译脚本**（token 流 + `stringtable.bin` 索引）。
  - `DNFLexCore` + `FlexLexerEngine.cpp`（vendored Flex 2.5.35）：解析明文文本脚本。
  - `RDARScriptStringManager` + `StringDictionary`：加载 `n_String.lst` 多语言字符串映射。
- **字符集编码规则（`ServerCommon/DNFFunctionLib/initCodePage.inc`，关键！）**：
  - `gClientEncoding = "UTF-8"`，`gDatabaseEncoding = "UTF-8"`；
  - `gScriptEncoding` 按编译宏区分：**`game` / `guild` / `auction` / `point` 为 `"GBK"`**（由 `-DDNF_SVC_GAME` 等宏激活），而 `manager` / `monitor` / `statics` / `community` / `dbmw` 为 **`"BIG5"`**。
  - **70s2n 适配提示**：若 70s2n `Script.pvf` 的 `stringtable.bin` 为 Big5 编码而 `df_game_r` 按 GBK 转换，需核对 `initCodePage.inc` 与实际 PVF 编码是否匹配（交由 `@protocol-analyst` 复核）。
- **`CDataManager::init()`（1,815 行）装载清单（147 个脚本/数据入口实证）**：
  - 核心基础：`n_String.lst`、`ExpTable.tbl`、`pricetable.tbl`、`ItemGroupName.tbl`、`common.dat`、`Etc/ServerParameter.etc`、`Etc/ItemTypeMaster.etc`
  - 物品与装备：`equipment.lst` (`STEquipmentScript`)、`stackable.lst` (`STStackableScript`)、`Etc/EquipmentPartSet.etc`、`Etc/EquipmentGradeSample.etc`、`Etc/RandomOption/*.etc`、`Etc/Upgrade.etc`、`Etc/Upgrade_Separate.etc`、`Etc/AmplifyItem.etc`、`Etc/AmplifyUpgrade.etc`、`Etc/Reseal.etc`、`Etc/chronicle.etc`、`CompoundAvatar.etc`、`bindsphere.etc`
  - 角色与技能：`Character.lst`、`SkillList.lst` (`STSkillScript`)、`PvPSkillTree.lst`、`Etc/PvPSkillPoint.etc`、`Creature.lst` (`CreatureScript`)、`expertjob.lst`、`Etc/ItemMakingSkill.etc`、`Etc/TitleBook.etc`、`Etc/AccountCargo.etc`、`Etc/LinkSystem/*.etc`
  - 世界、地下城与怪物：`WorldMap.lst`、`Dungeon.lst` (`STDungeonScript`)、`Map.lst` (`STMapScript`)、`StageMap.lst`、`Monster.lst` (`STMonsterScript`)、`PassiveObject.lst`、`AICharacter.lst`、`TowerList.lst`、`TowerOfDespair.etc`、`Etc/DeathTower.etc`、`Etc/HellParty.etc`、`Etc/UltimateDungeonList.etc`、`Etc/BloodClearReward.etc`、`Etc/AdvanceAltar/*.etc`、`Etc/WorldDrop.etc`、`Etc/Independent_Drop.etc`、`IndependentDrop.lst`
  - 任务与 NPC：`Npc.lst` (`NPCScript`)、`Quest.lst` (`STQuestScript`)、`n_Quest/TrainingQuest.lst`、`n_Quest/questParameter.etc`、`Etc/questshop.etc`、`Mission.lst`
  - 商城与商店：**`Etc/NewCashShop.etc`**（`CCeraShopGoods/importCashShopItemList.inc` 原生解析 `[cerashop banner]`、`[package]`、`[bonus item info]`、`[cart/gift/cerapoint disallowance]` 等节！）、`CashShop/NewArad_CashShop.shp`、`CashShop/Sudden_Shop_1..3.shp`、`Etc/PremiumList_New.etc`、`ItemShop.lst`、`Etc/SecretShop.etc`、`VendingMachine.lst`
  - 社交/安全/活动：`Etc/Guild.etc`、`ChatEmoticon.lst`、`Etc/slangname.etc`、`Etc/invalidName.etc`、`Etc/pvpChannelList.etc`、`Etc/FairPvPStat.etc`、`Event/*.evt`（22 个活动脚本）。

---

#### （4）数据库层：MySQL 封装、16+ 分库、存储过程与自动分表

- **连接池与 `db_type` 路由（`MySQL.cpp` / `DBMgr.cpp` / `GlobalData/QueryConnInfo.inc` / `docker/runtime/db_connect.sh`）**：
  - `df_game_r` 启动先连主库 `d_taiwan` 读取 `db_connect` 表，按 `db_server_group` 与 `db_type (1..15)` 建立最多 17 路 `MySQL` 实例（`MySQL` 对象 `sizeof=0x4208c`，含 `m_query[0x6001]` 与 `m_blob[10][0x6001]` 缓冲）：
    - `1` → `d_taiwan` | `2` → `taiwan_<db>` | `3` → `taiwan_<db>_2nd` | `4` → `taiwan_<db>_log` | `5` → `taiwan_<db>_web` | `6` → `taiwan_login` | `7` → `taiwan_prod` | `8` → `d_guild` | `9` → `taiwan_game_event` | `10` → `d_taiwan_secu` | `11` → `taiwan_login_play` | `12` → `taiwan_<db>_auction_gold` | `13` → `taiwan_se_event` | `14` → `taiwan_billing` | `15` → `d_technical_report`（另有 `d_channel_<db>`、`taiwan_<db>_auction_cera`、`tw`）。
  - **字符集关键约束**：数据库表定义虽为 `utf8`，但服务端按 **UTF-8 字节流经 `latin1` 连接存取**；`df_auction_r` / `df_point_r` 必须通过独立 `HOME/.my.cnf` 配置 `[UseSQL]\ndefault-character-set=latin1`，否则中文角色名/物主名必然乱码。
  - **DB 账号约定**：服务硬编码密码为 TEA 密文且仅支持前 8 位；除 `game` 外部分清风 1031 配置还使用 `supergod`/`chhappy`/`cash`。
- **实际调用的 MySQL 存储过程清单（全仓扫描确认共 9 个 `usp_*`）**：
  - `d_taiwan`：`usp_create_account('%s')`（`DB_Login/CreateAccount.inc`）
  - `taiwan_billing`（`TaiwanCash.h` & `TaiwanQueries.h`）：
    1. `usp_balance('%s', @out_balance, @out_result)`
    2. `usp_balance_point('%s', @out_balance, @out_point, @out_result)`
    3. `usp_purchase('%s', '%s', %u, %u, @out_tran, @out_code)`
    4. `usp_gift('%s', '%s', '%s', %u, %u, @out_tran, @out_code)`
    5. `usp_confirm(%s, @out_code)`
    6. `usp_cancel(%s, @out_code)`
    7. `usp_recharge('%s', '%s', '%s', %u, %d, @out_tran, @out_code)`
    8. `usp_point_process('%s', '%s', '%c', %u, %d, %d, %d, @out_code)`
- **反推补表与按日期分表运维体系**：
  - `docker/mysql/initdb/remake-extra.sql.in`（27.7 KB）补齐了原版 `init_sql.tgz` 缺失的 `cube_premium` 及 **53 张服务端 SQL 引用表**（详见 `docs/数据库.md`）。
  - `docker/mysql/initdb/20-periodic-tables.sh` 自动按 `LIKE` 预建 6 类按年月/季/年滚动的表（`auction_history[_buyer]_YYYYMM`、`log_response_time_YYYYMM`、`member_mousepass_history_YYYYMM`、`churn_reward_history_YYYYMM`、`prod_sale_entry_YYQ`、`member_punish_info_history_YYYY`），杜绝运行时 `Table doesn't exist (1146)` 报错。

---

#### （5）城镇同步、移动、聊天、组队、交易与个人商店

- **城镇与区域同步**：`GameWorld.cpp` + `Village.cpp` + `Area.cpp` + `TownAreaScript.cpp` 完整实现区域划分、进出城镇广播（`ENUM_NOTIPACKET_USER_AREA` / `AREA_USERS` / `USER_POSITION`）、攻城战/城镇入侵怪物（`CVillageMonsterMgr` / `CVillageObjectMgr`）与赛丽亚房间装饰（`SeriaRoomAniDeco`）。
- **聊天与社区**：世界/频道/队伍/公会/私聊、喇叭（`Packet_Monitor_MegaPhone`）、聊天表情（`CChattingEmoticonList`）、敏感词词法过滤（`SlangFilter` / `CSyncSlangFilter`）以及独立社区服 `df_community_r`（好友/黑名单/在线状态）。
- **组队与联机传输**：`CParty.cpp`（+ `CPartyDepsA2..D2`、`CPartyOnlyOrig`）+ `QuickParty.cpp`（快速组队与奖励）+ `CPartyTelePort.cpp`；网络层通过 `df_stun_r` 探测 NAT、`DisPatcher_ReqPeer`/`ResPeer` 交换 UDP 地址，NAT 穿透失败则自动回落至 `df_relay_r`（`CRelayBattleMgr`）转发。
- **玩家间交易与个人商店**：`CTradeSpace.cpp`（161 处引用，当面物品/金币交易状态机与金币管控钩子）+ `CPrivateStoreMgr.cpp`（198 处引用，个人摆摊开店/上架/购买/人偶分解机 `DisJoint`）。

---

#### （6）背包、装备、时装、宠物、称号与养成体系

- **核心物品内存结构 `Inven_Item`（`Inven_Item.h`，`#pragma pack(1)`，精确尺寸 `0x3d = 61` 字节）**：
  - `+0x00(1B)` 标志/封印、`+0x01(1B)` `ITEM_TYPE`、`+0x02(4B)` `item_idx`、`+0x06(1B)` 强化等级 `upgrade`、`+0x07(4B)` `add_info`（附魔/数量等）、`+0x0b(2B)` 耐久 `endurance`、`+0x0d(4B)` 杂项、`+0x11(14B)` `stAmplifyOption_t`（红字增幅类型与数值）、`+0x1f(20B)` `ChronicleRandomOptionInfo`（异界/假紫随机属性，含 `RandomOptionField`/`RandomOptionSeed`）、`+0x33(1B)` `UpgradeSeparateInfo`（独立锻造等级）、`+0x34(9B)` 保留槽。
- **存储容器**：`CInventory`（装备/消耗/材料/任务/副职业分页、扩展格 `CExpandEquipslot`）、`CCargo`（角色金库）、`CAccountCargo`（账号共享金库 + `DB_AccountCargoSync`）、`CItemLock`（装备锁）。
- **时装系统**：`AvatarItem` / `CAvatarItemMgr`（对象池管理）、`CCompoundAvatar`（时装合成/合天空）、`AvatarRechargeServer`（期限续费）、`AvatarConvertServer`、`AvatarFixedHiddenOptionServer`（隐藏属性）、`Arad_AvatarRoulette`、`RentAvatarDeps`（网吧租借时装）。
- **宠物与称号**：`CCreatureMgr` / `CCreature` / `CreatureScript` / `CArtifact`（宠物装备/饱食度/技能/进化）与 `CTitleBook`（称号簿分类解锁与属性加成）。
- **装备养成全链路**：
  - 强化：`CItemUpgrade`（含凯丽强化/保护券/活动折扣 `CReduceUpgradeItemPay`）
  - 锻造：`CItemUpgrade_Separate`（独立攻击锻造）
  - 增幅：`CItemAmplifier` + `Dispatcher_InvestItemAmplifyOption_impl`（异界气息净化/扭转/增幅）
  - 附魔与副职业：`CExpertJob` / `ExpertJobOnlyEnchanter` / `ExpertJobOnlyMaterial` / `ProfessionDisjointer` / `Dispatcher_Compound_Equipment_Upgrade_Card_impl`（魔卡合成）
  - 徽章：`EmblemCompoundServer` + `Dispatcher_CompoundEmblem_impl` + `Arad_EmblemReform`（镶嵌/合成/重铸）
  - 假紫随机属性：`RandomOption` / `CRandomOptionGiveNormal` / `CModifiedRandomOptionGive` / `Dispatcher_ModItemAttr_impl`（洗属性）。

---

#### （7）商城（Cash Shop）、NPC 商店与邮箱（Postal）

- **点券商城**：`CCeraShopGoods` 完整读取 `Etc/NewCashShop.etc`（+ 礼包/赠品/限购/购物车/送礼禁用规则），`CeraShop` / `CCeraShop_Special` / `CCeraShopAddRestrict` / `CItemLimitEdition` 处理限购与打折；`Dispatcher_BuyCeraShopItem_impl` / `Dispatcher_BuyCeraShopLimitItem_impl` 驱动 `TaiwanCash`（`taiwan_billing` 存储过程 `usp_purchase`/`usp_gift`/`usp_confirm`/`usp_cancel`/`usp_point_process`）与 `Arad_IPGProcess` / `Arad_MileageProcess` 完成扣费与积分结算。
- **NPC 商店与特色售卖**：`CItemShop`（NPC 买卖/回购/修理/一日商店 `OneADayItemShopEvent`）、`CSecretShop`（加百利神秘商店）、`VendingMachine`（自动售货机/魔盒）、`CQuestShop`（QP 技能商店）。
- **邮箱系统**：`CMailBox` / `CMailBoxHelper` + `DB_MailBox_{Req_List,Req_Send,Req_System_Multi_Mail,Dispatch,MailHelper}`，读写 `taiwan_<db>_2nd.letter` 与 `postal` 表，完整支持玩家寄信/附件/金币、系统批量发奖与拍卖行自动结算邮件。

---

#### （8）技能树、SP/TP、Buff 与战斗伤害架构

- **技能与加点体系**：`CSkill`（`sizeof=0x19c`，支持二转/觉醒适配 `STSecondGrowTypeFitness`、前置技能链、指令键 `STKeyCommandUnit`）+ `SkillSlot` + `ComboSkill` + `SkillChanger` + `Dispatcher_RefundSkill` / `Dispatcher_SkillInit`（免费/洗点水重置）+ `APSystem`（保存 `remain_sp`/`remain_sp_2nd`/`remain_sfp_1st`/`remain_sfp_2nd` 及双技能栏 `skill_slot`/`skill_slot_2nd` 到 `charac_info`/技能表）。
- **Buff 与全局效果**：`BuffInfo`、`EffectData`、`AdditionalEffectData`、`CGlobalEffectManager`（网吧/公会/活动/成长胶囊全局 Buff 下发与叠加）。
- **战斗与伤害结算机制（重要架构事实）**：与原版 DNF 一致，**实时动作碰撞、技能释放与伤害数值计算均在客户端（单人本地 / 组队 P2P 主机）完成**；服务端 `df_game_r` 通过 `CBattle_Field_kill_monster`、`CKillMonsterInfo_chain` 接收并核算击杀结果、经验与掉落，同时通过 `CHackLog_OverDamage`（内置 7 档等级段单次伤害上限 `{600, 1800, 3600, 25000, 55000, 70000, 700000}` 与 5 档副本倍率 `{2.0, 1.8, 1.7, 1.6, 1.0}`）及 `HackLog_InvalidUsingSkill` 做服务端反作弊阈值审查。

---

#### （9）地下城全生命周期（含深渊、高塔、异界、远古与 PvP）

- **标准副本流**：`CDungeon` + `CMap` + `CMonster` + `CBattle_Field` + `CParty` 完整覆盖选图（`DisPatcher_SelectDungeon`）→ 开图扣疲劳（`CParty::dungeon_start` / `CUser::FatigueUp` / `CFatigueBatteryHandle`）→ 房间切图与防跳图检测（`checkMoveMapHackCnt`）→ 刷怪/击杀/掉落（`CItemGenerator` + `CItemGeneratorMgr` + `MonsterIndependentDrop` + `DropLayoutDeps`）→ 领主击杀与通关评级/翻牌奖励（`CDungeonClear` / `CDungeonClearTracer` / `CClearReward` / `BestClearTime`）→ 回城（`GameWorld::out_from_dungeon`）。
- **深渊派对（Hell Party）**：518 处代码引用，加载 `Etc/HellParty.etc`，完整支持随机/非常困难/挑战书门票触发、深渊怪掉落与 `CHellPartyItemStatistic` 统计。
- **高塔与特殊玩法**：
  - 死亡之塔：`CDeathTower`（570 处引用）+ `CDeathTowerRanking`（4 排行榜）+ `Etc/DeathTower.etc`
  - 绝望之塔：`TowerOfDespairMgr`（226 处引用）+ `TowerOfDespair.etc`
  - 领主之塔 / 极限祭坛：`CBossTower` / `CBossStage` / `CBossPlay`（250 处引用）+ `advancealtar_*`（无尽/守护者祭坛，870 处引用）
  - 血之地下城：`CBloodDungeonRewardEvents` / `CharacBloodDungeon`（187 处引用）
  - 远古与异界：`AncientDungeon`（33 处）、`Etc/chronicle.etc`（135 处 `chronicle`）、`Dimension` / 抗魔与异界气息（626 处 `dimension`）
  - 大富翁 / 锦标赛 / 攻城战：`BlueMarble*`、`CTournamentDungeonReward`、`CAssaultMgr`
  - PvP 决斗场：`PvP_Room`、`WarRoom`、`WarField`、`CFairMatch`（公平 PK 场）、`CLeagueMatch`、`OnlinePreliminaryMatch`。

---

#### （10）公会、拍卖行、GM 命令、反外挂与插件扩展性

1. **公会系统**：独立进程 `df_guild_r` + `df_dbmw_r(dbmw_guild)` + 游戏服内 `CGuildServerProxy` + `CGuildAgitManager`（公会领地/仓库），支持建会、成员权限、公会经验/基金、公会技能、公会仓库、公会战（`DNFGuildWar`）与势力战（`PowerWar`）。
2. **拍卖行与经济机器人**：`df_auction_r`（金币）与 `df_point_r`（点券）共享 `ServerLab/Auction` 源码，在 `!remake_verify` 下已内置两项实用改动：① `HandlerFor_DB_.cpp` 修复中文物主/买家名 `0xc→0xd` 截断 Bug；② `AUCTION_BOT_OWNER_ID (-114514)` 黑洞账号 MOD，配合 `auction_bot/`（Python 3，含自带 PVF 读取器、价格仿真模型与 `:8088` Web 面板）可维持单机/小服拍卖行生态。
3. **GM 命令体系（源码实证全量清单）**：
   - **`game_master::CGameMasterMgr`（`GmRegister/CGameMasterMgr.inc`）**：完整注册 **80 个数字 ID 命令（`0x01..0x82`）+ 7 个字符串命令**（`bongfail`, `lv`, `recipeprob`, `cash`, `restrict`, `pcroomrewardreset`, `heromission`），涵盖瞬移、调爆率、调属性、发邮件道具、清背包/时装、重置任务/称号/成就、触发/关闭活动、控制深渊/掉落/副本难度、直接充值点券等。
   - **`DisPatcher_DebugCommand_cmds`（29 个内置 `//` 调试命令）**：包括加物品（`_debugCommandAddItem`）、加时装（`_debugCommandAddAvatar`）、清背包/时装/技能、一键满技能（`_debugCommandMasterNewSkill`）、升级/降级（`_debugCommandLevelUpDown`）、转职觉醒（`_debugCommandSetGrowType`）、设附魔（`_debugCommandSetEnchant`）、公会升级、隐身/显身、踢人、开启/关闭势力战与攻城战等（受 `user->isGMUser()` 鉴权保护）。
4. **多层反外挂体系**：
   - **TSS / `libtss_sdk.so` + `secsvr` 三件套**：通过外层游戏包 `0x25b`(AntiBot 上行) / `0x25c`(DP 加密上行) / `0x25d`(DP 回调) / `0x230`(AntiBot 下行) / `0x231`(DP 下行) 承载；在 `remake_verify=OFF` 下默认旁路了 `ProcessAntiBotInputWrapper` 周期轮询与 `0x25d` 回调惩罚，便于无腾讯后端环境稳定运行。
   - **Hades 反非法程序系统（`XNuclear::CHades` + `CHadesServerProxy`）**：完整复原 TCP 9 包（`0xfd2..0xfdd`）+ UDP 心跳（`0xfd8`）+ 外挂上报 `0x2b6` / 告警 `0x1bf` / 重置 `0xfe7` 与 `member_punish_info*` 落库（详见 `docs/hades_protocol.md`）。
   - **服务端内置风控**：`CHackAnalyzer`、`CHackLog_OverDamage`、`CHackLog_InvalidUsingSkill`、`CHackLog_InvalidAreaMove`、`CTraceMobDieHack`、`Secu_GoldControl`、`Secu_AccountHacking`、`CSecu_ProtectionField`、`CodeHackChecksum`、`WindowsPackFiles`（客户端文件校验）、`RestrictGeolocation`（GeoIP 区域限制）、`CaptchaGen`（FreeType 验证码/哥布林密码盘）。
5. **插件与扩展性评估（面向 70s2n `libmyth.so` 1:1 复刻）**：
   - `rednf` 本身**不包含**私服闭源外挂式插件加载框架（如 `libmyth.so` / DP 插件）；且 `df_game_r` 编译期通过 `-Wl,--dynamic-list=game_export.dynlist` 精确导出 3,016 个原版 `.dynsym` 符号。
   - **架构级利好**：由于我们拥有 100% 可编译的 C++ 源码，在 `remake_verify=OFF` 路线上**完全不需要**沿用脆弱的二进制内存 Hook（`libmyth.so` / Frida / DP 插件）！所有 70s2n 专属扩展（`myth.cfg` 11 项开关、无条件补丁、5 条 `//fd_*` GM 命令、`fd.charac_ex` 扩展表、以及 1031→0725 协议字段适配）均可直接以**干净的 `#if !remake_verify` 源码模块**（例如新增独立配置管理器 + Hook 点）原生编译进 `df_game_r`，兼具零 ABI 脆弱性、可调试性与 100% 可维护性！

---

## 4. 跨角色交接清单（供 `@protocol-analyst` 与 `@infra-verifier`）

### 4.1 致 `@protocol-analyst`：1031 协议/PVF/DB 精确对照锚点

| 核对项 | `rednf` (1031) 精确实现位置与常量 | 与 70s2n (0725) 重点比对点 |
|---|---|---|
| **网络帧头与加密** | C→S 13B `_header`（`CUser.h:1051`, `W7_UserOnlyC/Parsing.inc`）；S→C 15B `PacketBuf`（`PacketBuf.h`）；14 算法 `Cipher`（`Cipher.h`）；Channel 11B + `CRijndael`（`ChannelOld/DNFChannelServer/ChannelServiceApp.h`） | 核对 0725 `dnf.exe` 包头字节数、CRC 计算范围、14 算法顺序/密钥交换握手包格式 |
| **登录与版本校验** | `DisPatcherCore/dispatch_sig_1.inc`（opcode `1`：`patchTime<=3600` + Base64 RSA `GarenaAuthData` + `versionMajor==8` + `ServerParameter.m_358`） | 0725 登录包格式（是否走 Garena RSA Token 或标准/自定义 Token？`versionMajor` 与客户端版本号字段？） |
| **Opcode 全表** | `PacketNameTables.cpp`（607 CMD / 563 NOTI / 852 INTER）、`PacketDispatcher/PacketDispatcher.inc`（428 槽） | 逐一对拍 0725 关键业务包号偏移（登录/选角/建角/进镇/移动/背包/穿脱/技能/商城/邮件/进图/结算） |
| **核心结构体布局** | `Inven_Item` = **61B (`0x3d`)**（`Inven_Item.h`）；`CUser` = `0x8ec30`（`CUser.h`）；`CSkill` = `0x19c`（`CSkill.h`） | 对比 0725 `MakeItemList` / `MakeEquipList` / `make_basic_info` / 技能 / 角色列表封包字段长度差异 |
| **PVF 与编码** | `PackSet.cpp` (`g_AdditionalKey=0x81a79011`, `XOR_KEY=0`)；`initCodePage.inc` (`game`=GBK)；`CDataManager/init.inc` 加载 `Etc/NewCashShop.etc`、`n_String.lst` 等 147 项 | 核对 70s2n `Script.pvf`（233.5 MB, 3,093 `[package]` 行）的密钥、Big5/GBK 编码以及 `CCeraShopGoods/importCashShopItemList.inc` 能否无损解析全部 3,093 条礼包 |
| **数据库与存储过程** | `db_type 1..15`（`db_connect.sh`）；9 个 `usp_*`（`TaiwanCash.h`/`TaiwanQueries.h`）；53 张补表（`remake-extra.sql.in`） | 核对 70s2n MySQL 表字段差异（特别是 `charac_info`、`inventory`、`postal`、`usp_purchase` 参数签名、以及 `fd.charac_ex`） |
| **安全/外挂协议** | TSS/DP (`0x25b/0x25c/0x25d` ↔ `0x230/0x231`)；Hades (`0x2b6`/`0x1bf`) | 核对 70s2n 0725 是否禁用 TSS/DP（`Fd.dll` 与原版 `TerSafe.dll` 差异），以及选角界面的安全初始化依赖 |

### 4.2 致 `@infra-verifier`：本地构建与运行环境精确约束

1. **文件系统强约束**：必须在 **WSL2 ext4** 或 **Linux Docker 容器**内克隆与编译，严禁在 Windows NTFS 路径直接编译（68 组大小写冲突文件会静默损坏 `TimerDispatcher` / `TaiwanQueries` / `STMapScript` 等核心模块）。
2. **宿主/容器工具链依赖**：
   - Linux x86_64 + `dpkg --add-architecture i386`
   - 编译期：`cmake (>=3.16)`, `make`, `g++`, `g++-multilib`, `gcc-multilib`, `rpm2cpio`, `cpio`, `curl`, `python3`, `libssl-dev:i386`, `xz-utils`
   - 运行期：`libc6:i386`, `libgcc-s1:i386`, `libstdc++6:i386`, `zlib1g:i386`, `libjemalloc2:i386`, `socat`, `mariadb-client`, `openssl`, `geoip-database`（提供 `/usr/share/GeoIP/GeoIP.dat`）
   - 共享内存：`/dev/shm` 需扩容（Docker 建议 `shm_size: 8g`），若启用 `secsvr` 需同 IPC 命名空间 + `LD_PRELOAD=libtss_shmfix.so`。
3. **关键构建开关与已知陷阱**：
   - 使用默认 `-Dremake_verify=OFF`（现代路线）以获得最佳编译速度、ASan 调试与 70s2n 代码可修改性；
   - **强烈建议关闭 `-DDNF_DIAG=0`**（`remake/source/cmake/game/CMakeLists.txt:1143` 目前默认 `-DDNF_DIAG=1`，会导致每个收发包都打十六进制 Trace）；
   - `third_party` 静态库（`libmysqlclient.a`/`libyassl.a`/`libfreetype.a`）仍依赖 `toolchains/bootstrap.sh` 下载的 `c6root`（CentOS 6.10 GCC 4.4.7）与 FreeType 2.4.8 源码包；
   - `df_game_r` 链接 `libnxencryption.so`（来自 `.origin_1031` 或后续 2 函数开源桩）；
   - `df_auction_r` 与 `df_point_r` 必须配置独立 `HOME/.my.cnf`（`[UseSQL] default-character-set=latin1`）；
   - 服务启动顺序严格遵循 `stun → monitor → manager → relay → bridge(等待7000) → channel → dbmw×3 → auction/point/guild/statics/coserver/community → (可选 secsvr/gate) → game`；停服必须 **`SIGTERM` 优先等待 `df_game_r` 存档**。
