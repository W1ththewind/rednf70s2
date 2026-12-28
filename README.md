# rednf70s2 —— DNF 70 级版本原生 C++ 分布式服务端重构

面向 DNF 70 级版本（0725 客户端）的独立、原生 32-bit C++ 分布式游戏服务端完整重构工程。全部核心业务服务与安全组件均由 C++ 源码原生构建，**零闭源 Hook 插件依赖（无需 `LD_PRELOAD` 二进制补丁或 Frida 注入）**，原生内置 70 版本完整玩法体系、配置热重载扩展与全流程自动化端到端验收测试框架。

---

## 1. 项目简介与设计目标

`rednf70s2` 致力于构建一套**完全开源、可调试、可源码级二次开发、100% 本地闭环运行**的 70 级分布式服务端栈：

- **全栈原生 C++ 重构**：14 个分布式核心业务进程 + 3 个安全/反作弊守护进程（`secsvr`）+ 共享内存适配库（`libtss_shmfix.so`）全部源码可见、可控、可增量编译。
- **彻底告别闭源插件**：将 70 级版本所需的全部核心协议、技能窗口、装备打孔镶嵌、英雄/勇者/练习模式、永久属性持久化、完整 NPC 好感度、商城邮件、黑钻门禁与 GM 指令全部原生沉淀于 `Myth70s2n/` C++ 模块中，杜绝运行期闭源 Hook 带来的地址漂移、内存泄漏与跨线程竞争风险。
- **高可维护性与线程安全**：全部扩展模块采用 `#if !remake_verify` 编译守卫清晰隔离；所有独立数据库句柄统一通过 RAII `pthread_mutex_t` 保护；游戏主服通过 `SIGUSR2` 信号执行 7 线程汇合与在线角色完整落盘（约 3 秒优雅退出）。
- **原生二次开发与热重载**：通过 `myth.cfg` 提供 11 项玩法功能开关与 4 项原生扩展参数（伤害上限、等级上限、经验倍率、私网 GeoIP），支持游戏内 `//fd_cfg reload` **零重启实时热重载**。
- **全流程自动化回归**：配套覆盖握手、双开同步、技能/镶嵌/商城、副本/属性/洗点、好感度/GM 指令及热重载扩展的 6 套端到端协议与数据库回归测试脚本。

---

## 2. 分布式架构与进程拓扑

整个服务端采用经典多进程微服务架构，由 17 个常驻守护进程协同工作（14 个业务守护进程 + 3 个安全守护进程），全部进程共用本地 MySQL 5.7 存储层，并通过 `/dev/shm` 与安全代理通信：

```mermaid
flowchart TD
    CLIENT["0725 游戏客户端 (dnf.exe / 本地登录器)"]
    MYSQL[("MySQL 5.7\n22 业务库 + fd 扩展库")]
    PVF[("Script.pvf\n与 GeoIP.dat")]

    subgraph ENTRY["接入与路由层"]
        BRIDGE["df_bridge_r\nTCP 7000 大区列表"]
        CHANNEL["df_channel_r\nTCP 7001 频道列表"]
        STUN["df_stun_r\nUDP 2311/2312/2313 NAT 穿透"]
        RELAY["df_relay_r\nTCP/UDP 7200 战斗中继"]
    end

    subgraph CORE["核心游戏逻辑层"]
        GAME["df_game_r (siroco15)\nTCP 10015 / UDP 20015,30015\n内置 Myth70s2n 原生模块"]
        SECSVR["secsvr 安全套件\ngunnersvr / zergsvr(9000) / secagent"]
    end

    subgraph AUX["周边业务与数据中间件层"]
        GUILD["df_guild_r\nTCP 30503 公会"]
        COMM["df_community_r\nTCP 8200 社区/好友"]
        COSVR["df_coserver_r\nTCP 31100 协作服务"]
        MON["df_monitor_r / df_manager_r / df_statics_r\n监控 / 管理 / 统计"]
        DBMW["df_dbmw_r x3\nmnt / stat / guild 数据代理"]
    end

    CLIENT -->|"1. 获取大区"| BRIDGE
    CLIENT -->|"2. 获取频道"| CHANNEL
    CLIENT -->|"3. RSA-2048 令牌登录 & 主逻辑"| GAME
    CLIENT <-->|"4. 组队帧同步"| RELAY
    CLIENT <-->|"5. NAT 探测"| STUN

    GAME <-->|"共享内存 /dev/shm"| SECSVR
    GAME --> PVF
    GAME --> MYSQL
    GAME <--> GUILD
    GAME <--> COMM
    GAME <--> COSVR
    GAME <--> MON
    GUILD <--> DBMW
    MON <--> DBMW
    DBMW --> MYSQL
```

### 运行守护进程与端口清单（17 进程全栈）

| 类别 | 守护进程 | 默认端口 / 通信方式 | 核心职责 |
| :--- | :--- | :--- | :--- |
| **接入路由** | `df_bridge_r` | `TCP 7000` | 大区信息下发与入口路由 |
| **接入路由** | `df_channel_r` | `TCP 7001` | 频道在线人数、状态与入口地址下发（Rijndael 加密） |
| **网络协作** | `df_stun_r` | `UDP 2311 / 2312 / 2313` | 客户端 P2P NAT 类型探测 |
| **网络协作** | `df_relay_r` | `TCP/UDP 7200` | 组队与副本战斗实时数据中继 |
| **核心主服** | `df_game_r` | `TCP 10015`, `UDP 20015 / 30015` | 角色、城镇、副本、技能、物品、商城、好感度、GM 与全部 `Myth70s2n` 原生系统 |
| **安全套件** | `gunnersvr` / `zergsvr` / `secagent` | `TCP 9000` + `/dev/shm` | TSS 协议封包封装与本地安全校验（搭配 `libtss_shmfix.so` 稳定运行） |
| **公会社交** | `df_guild_r` | `TCP 30503` | 公会创建、成员管理、等级与势力信息 |
| **公会社交** | `df_community_r` | `TCP 8200` | 好友、私聊与跨频道社区通知 |
| **辅助运维** | `df_coserver_r` | `TCP 31100` | 跨服协作与辅助消息转发 |
| **辅助运维** | `df_monitor_r` | `TCP 30303` | 频道健康监控、全服满级公告广播 |
| **辅助运维** | `df_manager_r` | `TCP 30403` | 集群管理与控制指令分发 |
| **辅助运维** | `df_statics_r` | `TCP 30703` | 实时玩法与在线统计汇总 |
| **数据代理** | `df_dbmw_r` (×3) | `TCP 20203 / 20303 / 20403` | `dbmw_mnt` / `dbmw_stat` / `dbmw_guild` 异步数据库代理 |

> **说明**：`df_auction_r`（拍卖行）与 `df_point_r`（点数服务）在当前 70 版本部署中默认不启用；当客户端触发拍卖行查询（`CMD 189`）时，`df_game_r` 会平滑返回 `0x8c`（`IsAuctionServerDisconnected`），不产生任何报错或进程异常。

---

## 3. 原生功能体系全景

### 3.1 网络协议栈、加密与鉴权
- **全算法通信加密**：完整实现频道服 11 字节 Rijndael 帧，以及游戏服 13/15 字节协议头、14 算法动态 `Cipher` 套件（TEA / Blowfish / CAST5 / KASUMI / SKIPJACK 等）、zlib 压缩与 CRC32 校验。
- **RSA-2048 令牌鉴权**：`Taiwan::AuthGarenaToken::decrypt` 原生校验 46 字节大端 `GarenaAuthData` 明文签名；客户端与登录器使用本地独立签发的 RSA-2048 密钥对完成登录。
- **私网 GeoIP 放行与内存修复**：支持内网 / 局域网 IP 无障碍登录；修复角色切换 `iconv_t` 句柄泄漏（消除 2.52 GB 虚拟地址空间泄漏），主服常驻 `VmSize` 稳定在 `~1.4–1.6 GB`。

### 3.2 PVF 脚本引擎与 MySQL 持久化层
- **二进制 PVF 脚本加载**：原生解析 `Script.pvf` 内的装备、消耗品、技能、副本、怪物、任务、NPC 与商城配置（`CompiledDNFLexCore` + `stringtable.bin`）。
- **高可靠数据落盘**：对接 MySQL 5.7 22 业务库及 `fd` 扩展库；扩展模块中涉及的 3 个独立 MySQL 句柄（`fd.charac_ex`、`taiwan_cain.charac_npc`、`d_guild.power_war_statue_ranker`）均通过 RAII `pthread_mutex_t` 实现跨线程互斥保护，无并发竞态。

### 3.3 核心玩法与多人实时同步
- **城镇与社交**：支持单/双开城镇实时可视、移动广播、聊天、切区、面对面交易、摆摊、装备强化与公会系统。
- **组队与副本生命周期**：完整支持单人/多人组队入图、Relay/STUN 战斗同步、怪物刷新掉落、深渊、死亡之塔/绝望之塔、异界/远古与通关翻牌结算。

### 3.4 复古 5×38 技能窗口与 8 快捷栏
- 原生适配 0725 复古技能树界面（5×38 槽位布局与 `0xC4` UI 分组映射）、8 格技能快捷栏、建角初始技能自动装配、技能升级与洗点返还。

### 3.5 普通装备打孔与徽章镶嵌（`0xEF+25B`）
- 物品序列化层在 `InterfacePacketBuf::put_packet` 原生输出 `0xEF` + 25 字节装备徽章镶嵌数据，与客户端 UI 逐字节对齐。
- 原生实现 `CMD 0xD1`（装备打孔）与 `CMD 0xCC`（徽章镶嵌），并补齐物品 GUID 生成、回购记录、邮件认证与物品拷贝/重置守卫；同时支持通过配置一键隐藏时装徽章孔。

### 3.6 高阶副本模式与角色扩展属性（`fd.charac_ex`）
- **副本模式**：完整支持英雄级难度（`diff=4`）、勇者/异界模式（`62..67`）与练习模式，以及通关奖励与任务清除过滤校验。
- **永久扩展属性与增量 SP**：通过 `fd.charac_ex` 48 字节 BLOB 持久化 12 项永久属性书（力量/智力/体力/精神/物理暴击/魔法暴击/独立/属强等）与角色属性重算；实现随经验递增实时发放 SP，并在 `//lethe` 洗点时完整保留已获得的扩展 SP/TP。

### 3.7 完整原生 NPC 好感度系统
- **数据持久化**：原生读写 `taiwan_cain.charac_npc`（600 字节 = 50 槽位 × 12 字节 `NpcFavorSlot`）。
- **状态同步与定时驱动**：NPC 初始心情设置、`TimerNPCMoodChange` 100 秒周期心情刷新、选角自动下发 `NOTI 0xC2` 全量好感状态。
- **赠礼、回礼与副本 Buff**：
  - `CMD 0xE1` 赠礼协议精确返回 44 字节回执，精确校验每日赠礼次数上限（`curDailyCount >= maxDaily`，达上限拒绝时不污染计数器）；背包满时自动触发系统邮件回退（标题 `回赠礼物`）。
  - `CMD 0x114` 按 NPC 信赖持续天数下发副本好感 Buff；支持每日疲劳刷新衰减、信赖上限控制与角色升级贺礼邮件。

### 3.8 商城、计费与系统邮件
- 原生解析 `Etc/NewCashShop.etc` 商城目录并对接 `taiwan_billing` 扣款与流水记录；实现超 10 附件系统邮件自动拆分发送，确保大批量奖励零丢失。

### 3.9 特色开关与玩法修复
- 时装分解解锁、摆摊格子扩展（6 格 → 13 格）与时装摆摊开关、街头争霸开关。
- 攻城复仇地下城入场条件计算（5–9→1、10–14→2、≥15→3）、势力战雕像排名跨线程 DB 加载（`d_guild.power_war_statue_ranker`）、阶梯通关奖励（`2/4/6/8/10` 次发 `0x29f333`）、自动售货机/魔盒非黑钻拦截弹窗（`NOTI 0xE9` + `0xDA/0x10`）。

### 3.10 `myth.cfg` 热重载配置与 7 条 `//fd_*` GM 命令

主服启动时读取运行目录 `./myth.cfg`（模板见 [`tools/70s2n_local/myth.cfg.example`](tools/70s2n_local/myth.cfg.example)）：

| 分区 | 配置键（中文 / 英文别名） | 默认值 | 说明 |
| :--- | :--- | :---: | :--- |
| `[服务端功能]` | `英雄级开启` / `enable_hero_difficulty` | `1` | 英雄级地下城难度 |
| `[服务端功能]` | `复古技能窗口开启` / `enable_retro_skill_window` | `1` | 5×38 复古技能窗口与映射 |
| `[服务端功能]` | `装备镶嵌开启` / `enable_equip_jewel` | `1` | 普通装备打孔与徽章镶嵌 |
| `[服务端功能]` | `屏蔽时装镶嵌孔开启` / `suppress_avatar_jewel_socket` | `1` | 隐藏时装徽章孔位 |
| `[服务端功能]` | `好感度开启` / `enable_npc_favor` | `1` | 原生 NPC 好感度全系统 |
| `[服务端功能]` | `角色基础属性开启` / `enable_charac_base_stat` | `1` | 角色基础属性、`fd.charac_ex` 与增量 SP |
| `[服务端功能]` | `勇者模式开启` / `enable_champion_mode` | `1` | 勇者/异界地下城模式 |
| `[服务端功能]` | `解除时装摆摊限制开启` / `enable_avatar_private_store` | `0` | 允许时装上架个人商店 |
| `[服务端功能]` | `练习模式开启` / `enable_practice_mode` | `1` | 副本练习模式 |
| `[服务端功能]` | `街头争霸开启` / `enable_street_pvp` | `1` | 城镇街头争霸切磋 |
| `[服务端功能]` | `摆摊格子扩展开启` / `expand_private_store_slots` | `0` | 摆摊栏位从 6 格扩展至 13 格 |
| `[本地扩展]` | `放行私网GeoIP` / `allow_private_geoip` | `1` | 放行私网 / 局域网客户端 IP |
| `[本地扩展]` | `单次伤害上限` / `over_damage_limit` | `0` | 覆盖副本/死亡之塔/绝望之塔伤害检测阈值（`0` 为默认） |
| `[本地扩展]` | `最高等级上限` / `max_level_override` | `0` | 覆盖角色升级等级上限（`0` 为默认 `85`） |
| `[本地扩展]` | `经验倍率百分比` / `exp_rate_percent` | `100` | 全局经验获取倍率（`100` = `1.0x`，`200` = `2.0x`） |

**内置 7 条 GM 命令**（需具备 GM 账号与角色权限）：

| GM 命令 | 功能说明 |
| :--- | :--- |
| `//fd_tod reload` | 触发绝望之塔数据热重载 |
| `//fd_ranker reload` | 重新加载势力战雕像排名信息 |
| `//fd_ranker set <1..3> <charac_no>` | 原子更新雕像排名（线程安全写库并立即刷新） |
| `//fd_ext reset` | 重置并重算角色 `fd.charac_ex` 48B 扩展属性 |
| `//fd_q reset` | 重置当前角色任务清除标记 |
| `//fd_mail <itemId> <count> [useMail]` | 发放测试物品（`0` 直接进背包含 `slot>=0` 守卫，`1` 走系统邮件） |
| `//fd_cfg [reload]` | **实时查看或零重启热重载 `./myth.cfg`** 并弹窗回显实时引擎阈值与全部开关 |
| `//fd_exp <delta>` | 调用真实 `CUser::gain_exp_sp` 发放经验并回显等级/经验变化（用于验证经验倍率与等级上限） |

---

## 4. 源码目录结构

```text
.
├── README.md                                          # 项目总览与从零构建部署指南
├── LICENSE                                            # CC BY-NC-SA 4.0 许可协议
├── remake/
│   ├── source/                                        # 14 个核心业务服务 C++ 源码与 CMake 工程
│   │   ├── CMakeLists.txt                             # 顶层 CMake 入口
│   │   ├── cmake/                                     # 各服务构建配置（game/channel/bridge/guild 等）
│   │   ├── DNFServer/
│   │   │   ├── GameServer/Game/
│   │   │   │   └── Myth70s2n/                         # 70 级核心原生功能与二次开发扩展模块
│   │   │   │       ├── MythConfig.{h,cpp}             # myth.cfg 解析、ResetDefaults 与热重载
│   │   │   │       ├── MythPack2.{h,cpp}              # 复古 5×38 技能窗 / 装备打孔镶嵌 / 时装孔屏蔽
│   │   │   │       ├── MythPack3.{h,cpp}              # 英雄/勇者/练习 / fd.charac_ex / 增量 SP
│   │   │   │       ├── MythPack4NpcFavor.{h,cpp}      # 原生 NPC 好感度系统
│   │   │   │       └── MythPack5FixesAndGm.{h,cpp}    # 玩法开关、雕像加载与 //fd_* GM 命令
│   │   │   ├── ServerCommon/                          # 通用网络、加密、数据包与数据库组件
│   │   │   └── StunServer/                            # STUN NAT 穿透服务源码
│   │   ├── ChannelOld/                                # 频道服务源码
│   │   ├── Community/                                 # 社区服务源码
│   │   ├── DNFShared/                                 # 跨服务共享协议与数据结构
│   │   └── Library/ & Library3rd/                     # 基础库与第三方依赖封装
│   ├── secsvr/                                        # 安全服务三件套源码（gunnersvr / zergsvr / secagent）
│   └── runtime/                                       # 运行期共享内存适配库源码（libtss_shmfix）
├── toolchains/
│   └── bootstrap.sh                                   # 32 位交叉工具链与依赖一键准备脚本
├── docker/                                            # 容器化构建与编排参考文件
├── docs/
│   ├── 70s2n_parity/                                  # 70 版本全周期架构分析、差异矩阵与验收手册
│   │   ├── 01_rednf源码全景分析.md
│   │   ├── 02_1031与70s2n协议及功能差异矩阵.md
│   │   ├── 03_本地搭建与分阶段1比1复刻路线图.md
│   │   └── 04_M0至M6全量1比1复刻验收与二开指南.md
│   └── ...                                            # TSS 共享内存、数据库、运维排障专项参考文档
└── tools/
    └── 70s2n_local/                                   # 本地运维控制、客户端沙盒配置与自动化回归工具
        ├── rednf_ctl.sh                               # 17 守护进程启停控制（SIGUSR2 优雅退出）
        ├── myth.cfg.example                           # 默认玩法开关与 [本地扩展] 配置模板
        ├── dnf_cipher_helper.cpp                      # 协议测试 14 算法 Cipher 辅助源码
        ├── proto_smoke.py                             # Bridge / Channel / Game 协议冒烟脚本
        ├── test_m2_dual_sync.py                       # 双开城镇同步/移动/聊天自动化测试
        ├── test_m3_pack2.py                           # 复古技能/装备镶嵌/商城/多封邮件测试
        ├── test_m4_pack3.py                           # charac_ex/英雄/练习/组队进图/Relay 测试
        ├── test_m5_pack4_5.py                         # NPC 好感度/黑钻门禁/GM 命令/核心玩法测试
        ├── test_m6_hardening_and_ext.py               # 线程安全边界与 myth.cfg 热重载扩展测试
        ├── launch_local_client.py                     # 本地 RSA-2048 签发令牌直启客户端工具
        ├── setup_test_client.ps1                      # 独立沙盒测试客户端隔离部署脚本
        ├── setup_local_launcher.py                    # 本地化登录器 RSA 替换与加密配置生成工具
        ├── run_full_m1_to_m6_regression.ps1           # 一键全量 6 套件端到端回归验收脚本
        └── verify_client_untouched.ps1                # 原始客户端零修改 SHA-256 完整性守卫
```

---

## 5. 从零开始构建与部署指南

### 5.1 系统与环境要求

| 组件 | 推荐规格与硬性要求 |
| :--- | :--- |
| **操作系统** | x86_64 Linux（已在 **Debian 13 `trixie`** 完整验证），推荐 VMware / 物理机 / WSL2 |
| **文件系统** | **必须为大小写敏感的 Linux 原生 ext4/xfs**（源码目录存在大小写敏感文件名，严禁在 NTFS/FAT 挂载目录下直接编译） |
| **内存与 `/dev/shm`** | 宿主机内存建议 `>= 8 GB`；**`/dev/shm` 建议 `>= 8 GB`**（保障 `secsvr` TSS 共享内存总线稳定初始化） |
| **数据库** | **MySQL 5.7**（推荐 5.7.44，开启 `default-authentication-plugin=mysql_native_password`，`sql_mode=NO_ENGINE_SUBSTITUTION`） |
| **编译依赖** | `cmake`, `g++-multilib`, `libssl-dev:i386`, `rpm2cpio`, `cpio`, `curl`, `netcat-openbsd`, `python3` |

安装 Debian 13 基础编译依赖：

```bash
sudo dpkg --add-architecture i386
sudo apt update
sudo apt install -y build-essential cmake g++-multilib libssl-dev:i386 \
    rpm2cpio cpio curl python3 netcat-openbsd git
```

### 5.2 工具链准备与全量编译

```bash
# 1. 克隆代码至大小写敏感的 Linux ext4 目录
git clone https://github.com/W1ththewind/rednf70s2.git /opt/rednf
cd /opt/rednf

# 2. 引导 32 位交叉工具链与所需静态/动态库
bash toolchains/bootstrap.sh

# 3. 配置并全量编译 14 个核心业务服务（默认 remake_verify=OFF 现代运行路线）
cmake -S remake/source -B remake/build -Dremake_verify=OFF -DDNF_DIAG=OFF
cmake --build remake/build -j$(nproc)

# 核心产物位于：
#   remake/build/game/df_game_r
#   remake/build/{bridge,channel,relay,stun,monitor,manager,guild,statics,coserver,community,dbmw}/df_*_r
#   remake/build/geoip/libGeoIP.so.1
```

> 安全服务套件 `remake/secsvr/`（`gunnersvr` / `zergsvr` / `secagent`）及运行期共享内存适配库 `remake/runtime/`（`libtss_shmfix.so`）同样提供完整源码，编译后分别部署至运行目录 `neople/secsvr/` 与 `neople/game/` 即可。

### 5.3 数据库初始化与运行资源准备

本仓库严格遵守版权与安全边界，**不包含任何专有游戏资源、客户端文件或密钥**。首次部署运行目录（例如 `/opt/rednf_runtime/neople/`）前，请自行准备以下运行资产：

1. **游戏脚本与地理库**：将您的合法 `Script.pvf` 与 `GeoIP.dat` 放入 `neople/game/`。
2. **本地独立 RSA-2048 密钥对**：在本地生成专属密钥对（严禁复用任何外部生产私钥）：
   ```bash
   openssl genrsa -out privatekey.pem 2048
   openssl rsa -in privatekey.pem -pubout -out publickey.pem
   cp publickey.pem /opt/rednf_runtime/neople/game/publickey.pem
   ```
3. **MySQL 5.7 初始化**：创建 22 个业务库及 `fd` 扩展库（含 `fd.charac_ex`、`taiwan_cain.charac_npc`、`d_guild.power_war_statue_ranker`、业务存储过程与触发器），并在本地数据库配置专用账号，将加密后的库连接配置写入各服务 `.cfg` 与 `d_taiwan.db_connect`。
4. **玩法配置文件**：复制模板到游戏主服运行目录：
   ```bash
   cp tools/70s2n_local/myth.cfg.example /opt/rednf_runtime/neople/game/myth.cfg
   cp tools/70s2n_local/rednf_ctl.sh /opt/rednf_runtime/rednf_ctl.sh
   chmod +x /opt/rednf_runtime/rednf_ctl.sh
   ```

### 5.4 服务启停与 `SIGUSR2` 优雅落盘

使用 [`tools/70s2n_local/rednf_ctl.sh`](tools/70s2n_local/rednf_ctl.sh) 统一管理全部 17 个守护进程（可通过环境变量 `REDNF_VM_IP` 指定监听 IP）：

```bash
export REDNF_VM_IP=192.168.200.100

# 按依赖顺序一键拉起全部 17 个守护进程（加载 Script.pvf 约需 20–60 秒）
/opt/rednf_runtime/rednf_ctl.sh start

# 查看全部 17 进程状态、监听端口与 /dev/shm 状态
/opt/rednf_runtime/rednf_ctl.sh status

# 仅重启游戏主服（自动发送 SIGUSR2 等待角色数据落盘与 7 线程汇合后再拉起）
/opt/rednf_runtime/rednf_ctl.sh restart-game

# 全栈优雅停服
/opt/rednf_runtime/rednf_ctl.sh stop
```

> **运维铁律**：重启或停止 `df_game_r` 必须优先发送 **`SIGUSR2`（信号 12）** 而非直接 `SIGKILL`，否则会跳过在线角色回写流程导致回档。`rednf_ctl.sh` 已默认内置 `SIGUSR2` 优雅退出逻辑（实测约 3 秒完成）。

### 5.5 本地沙盒客户端接入（两种方式无缝共存）

为确保原始客户端零污染，所有本地测试均在独立的 `test_client\` 沙盒副本中执行：

1. **构建独立测试端并验证原端零改动**：
   ```powershell
   # 在 Windows 宿主机生成原始客户端 SHA-256 基线，并创建独立 test_client 副本指向本地 VM IP
   $env:REDNF_DB_PASS = "<你的本地游戏DB密码>"
   powershell -ExecutionPolicy Bypass -File tools\70s2n_local\setup_test_client.ps1 -ServerIp 192.168.200.100
   ```
2. **方式 A — 原生登录器登录（支持注册账号 / 改密 / 选服启动）**：
   ```powershell
   # 将 test_client\DNF启动.exe 替换为本地 RSA-2048 密钥对，并生成指向本地 MySQL 的加密配置
   $env:REDNF_CONN_INI_KEY = "<你的本地登录器配置密钥>"
   python tools\70s2n_local\setup_local_launcher.py --server-ip 192.168.200.100 --db-user game --db-pass "$env:REDNF_DB_PASS"
   # 随后直接双击运行 test_client\DNF启动.exe 即可注册与登录
   ```
3. **方式 B — 脚本直启调试（免登录器，支持快速单开 / 双开联调）**：
   ```powershell
   # 本地签发 46 字节 GarenaAuthData RSA-2048 令牌直接拉起 dnf.exe
   python tools\70s2n_local\launch_local_client.py --server-ip 192.168.200.100 --account localtest01 --uid 1001
   ```

两种接入方式共享同一本地 RSA-2048 密钥对，**无需重启 `df_game_r` 即可随时混用**。

---

## 6. 二次开发与自动化回归测试

### 6.1 源码级二次开发工作流

所有自定义玩法逻辑建议集中放置在 `remake/source/DNFServer/GameServer/Game/Myth70s2n/` 目录下，并在核心分发或实体 `.inc` 文件中以最小钩子接入：

```cpp
#if !remake_verify
    if (Myth70s2n::Config::Get().enableMyCustomFeature)
    {
        Myth70s2n::HandleMyCustomFeature(this);
    }
#endif
```

修改后只需增量编译 `df_game_r` 并优雅热更，整个闭环耗时不到 1 分钟：

```bash
# 1. 增量构建 df_game_r（修改单个 .cpp 约 5–10 秒，修改头文件约 30 秒）
cmake --build /opt/rednf/remake/build/game -j$(nproc)

# 2. 优雅停服 -> 覆盖二进制 -> 拉起主服
pkill -USR2 -x df_game_r && sleep 4
cp -p /opt/rednf/remake/build/game/df_game_r /opt/rednf_runtime/neople/game/df_game_r
/opt/rednf_runtime/rednf_ctl.sh restart-game
```

### 6.2 零重启热重载扩展演示（`myth.cfg` + `//fd_cfg reload`）

编辑运行目录 `/opt/rednf_runtime/neople/game/myth.cfg` 中的 `[本地扩展]`：

```ini
[本地扩展]
放行私网GeoIP=1
单次伤害上限=9999999
最高等级上限=75
经验倍率百分比=250
```

在游戏内以 GM 账号发送 `//fd_cfg reload`，主服会立即重载配置文件并弹出 `NOTI 0xE9` 确认框回显当前真实生效的引擎参数（如 `dmgCap=9999999 tower=9999999 boss=9999999 maxLv=75 expRate=250%`），随后发送 `//fd_exp 1000` 可即时观测经验倍率与等级上限生效，全程**无需重启服务端**。

### 6.3 全量 6 套件端到端自动化回归

先编译协议测试辅助工具 `dnf_cipher_helper.cpp` 部署至 VM `/opt/rednf_runtime/tools/`，再于 Windows 宿主机通过环境变量传入凭证，一键执行全部 6 套回归与安全门禁（全流程约 3 分钟）：

```powershell
$env:REDNF_SSH_KEY         = "<你的本地VM_SSH私钥路径>"
$env:REDNF_MYSQL_ROOT_PASS = "<你的本地MySQL_root密码>"
$env:REDNF_DB_PASS         = "<你的本地游戏DB密码>"

powershell -ExecutionPolicy Bypass -File tools\70s2n_local\run_full_m1_to_m6_regression.ps1 -VmIp 192.168.200.100
```

回归套件自动校验以下全部维度：
1. **协议冒烟 (`proto_smoke.py`)**：Bridge 7000 → Channel 7001 → Game 10015 全链路握手、密钥交换与登录。
2. **双开城镇同步 (`test_m2_dual_sync.py`)**：双客户端同城可见、移动广播、聊天同步与切区切换。
3. **核心系统 (`test_m3_pack2.py`)**：新角 5×38 技能、装备打孔/徽章镶嵌（`0xEF+25B`）、商城扣款、多附件拆分邮件与落盘持久化。
4. **副本与成长 (`test_m4_pack3.py`)**：`fd.charac_ex` 48B 属性、增量 SP、`//lethe` 洗点、英雄级/练习模式、双人组队入图与 Relay/STUN。
5. **好感度与 GM (`test_m5_pack4_5.py`)**：NPC 好感度 `0xC2`/`0xE1`/`0x114`、黑钻门禁 `0xDA`/`0xE9`、全部 `//fd_*` GM 命令与摆摊/公会/强化/交易/街头争霸回归。
6. **加固与扩展 (`test_m6_hardening_and_ext.py`)**：每日赠礼精确边界、雕像跨线程并发、`//fd_mail` 异常物品守卫，以及 `myth.cfg` + `//fd_cfg reload` + `//fd_exp` 实时热重载验证。
7. **最终健康与安全门禁**：全程 `df_game_r` PID 零漂移、17/17 进程存活、`Log*.error = 0 B`、`[CHECK SUM] = 0`、以及原客户端 SHA-256 零修改校验通过。

---

## 7. 文档索引与许可/安全声明

### 深度技术文档

| 文档 | 内容摘要 |
| :--- | :--- |
| [`docs/70s2n_parity/01_rednf源码全景分析.md`](docs/70s2n_parity/01_rednf源码全景分析.md) | 服务端架构全景、子系统代码规模、网络/PVF/数据库/核心玩法模块详述 |
| [`docs/70s2n_parity/02_1031与70s2n协议及功能差异矩阵.md`](docs/70s2n_parity/02_1031与70s2n协议及功能差异矩阵.md) | 70 级版本客户端与服务端双端协议规格、数据结构偏移、开关与特性完整规格书 |
| [`docs/70s2n_parity/03_本地搭建与分阶段1比1复刻路线图.md`](docs/70s2n_parity/03_本地搭建与分阶段1比1复刻路线图.md) | 独立本地开发环境搭建、MySQL 5.7 隔离方案与分阶段工程落地路线 |
| [`docs/70s2n_parity/04_M0至M6全量1比1复刻验收与二开指南.md`](docs/70s2n_parity/04_M0至M6全量1比1复刻验收与二开指南.md) | 全量验收矩阵、日常运维 SOP、原生登录器本地化配置与源码二开实操手册 |
| [`docs/TSS_SHM_CHROOT.md`](docs/TSS_SHM_CHROOT.md) | `secsvr` TSS 共享内存总线机制与运行排障参考 |
| [`docs/数据库.md`](docs/数据库.md) | 数据库结构、字符集与存储过程参考 |
| [`docs/运维与排障.md`](docs/运维与排障.md) | 日常日志排查、常见报错处理与重启存盘注意事项 |

### 许可协议与免责声明

**本仓库仅供个人学习、系统架构研究与技术交流使用，严禁任何形式的商业用途。**

1. **许可协议**：本仓库原创内容依据 [知识共享 署名-非商业性使用-相同方式共享 4.0 国际许可协议（CC BY-NC-SA 4.0）](https://creativecommons.org/licenses/by-nc-sa/4.0/legalcode.zh-hans) 授权，详见 [`LICENSE`](LICENSE)。
2. **严禁商用**：不得将本仓库的全部或部分代码用于任何营利活动（包括但不限于运营收费私服、出售或出租服务程序、植入付费或广告变现）。
3. **第三方知识产权**：项目所涉游戏名称、商标、客户端程序及游戏资源（如 `Script.pvf`、`*.NPK` 等）的著作权与其他权利均归各自权利人所有。**本仓库不包含、亦不提供任何受版权保护的客户端文件、游戏资源包、编译二进制或第三方密钥。**
4. **安全与合规**：所有配置文件与脚本均已去除任何真实服务器地址、口令与私钥；使用者须自行确保使用行为符合当地法律法规并独立承担全部风险与责任。
