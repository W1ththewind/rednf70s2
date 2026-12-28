# rednf70s2 — 70s2n 本地 1:1 开源复刻服务端

基于开源 [`rednf`](https://github.com/W1ththewind/rednf)（1031 服务端源码重建）实现的 **70s2n（0725 客户端 + 1031 服务端）本地 100% 原生 32-bit C++ 复刻版**，彻底摆脱闭源 `libmyth.so` 依赖，保留 `#if !remake_verify` 编译守卫以便随时回归原版 1031 验证，并提供面向本地二次开发的配置热重载扩展能力。

---

## 核心特性（M0–M6 全量验收通过）

- **全栈 17 守护进程原生构建与运行**：
  - 14 个核心游戏服务：`df_stun_r`, `df_monitor_r`, `df_manager_r`, `df_relay_r`, `df_bridge_r`, `df_channel_r`, `df_dbmw_r` (×3: `mnt`/`stat`/`guild`), `df_guild_r`, `df_statics_r`, `df_coserver_r`, `df_community_r`, `df_game_r`。
  - 3 个本地安全/反作弊守护进程：`secsvr` (`gunnersvr`, `zergsvr`, `secagent` + `libtss_shmfix.so`)。
  - *注：`df_auction_r` / `df_point_r` 默认未启用，与 70s2n 生产架构一致。*
- **零 `libmyth.so` 依赖 — 100% 原生 C++ `Myth70s2n` 复刻模块**（`remake/source/DNFServer/GameServer/Game/Myth70s2n/`）：
  - **Pack 1（基础框架与启动修复）**：`myth.cfg` 原生 UTF-8 配置解析、`CharacSetSwitch` `iconv_t` 句柄泄漏修复（消除 2.52 GB VAS 泄漏）、`DNF_DIAG` 编译开关、`CodeHack` / 私网 GeoIP 放行、`ImportStackableScript` 原版兼容。
  - **Pack 2（技能窗口 / 装备镶嵌 / 商城 / 邮件）**：复古 5×38 技能窗口 + `0xC4` 映射、装备徽章镶嵌系统（`0xEF+25B` 序列化前缀、`CMD 0xD1` 打孔、`CMD 0xCC` 镶嵌、GUID/回购/邮件守卫）、隐藏时装徽章孔、超 10 附件系统邮件自动拆分、商城与 `AddAvatarItem` 对齐。
  - **Pack 3（副本难度 / 角色扩展属性 / 经验转 SP）**：英雄级难度 (`4`)、勇者/异界模式 (`62..67`)、练习模式、基础属性修正、`fd.charac_ex` 48 字节 BLOB 持久化与 12 本属性书、增量经验转 SP、`//lethe` 洗点 SP/TP 保留、任务清除过滤与通关奖励修正。
  - **Pack 4（原生 NPC 好感度系统）**：独立线程安全 MySQL 连接操作 `taiwan_cain.charac_npc`（600B = 50×12B）、NPC 初始心情与 100s 周期定时器、`NOTI 0xC2` 选角同步、每日衰减与信任期限邮件、升级赠礼、`CMD 0xE1` 赠礼（含满背包邮件回退 `回赠礼物` 与每日上限精确边界修复）及 `CMD 0x114` 副本好感 Buff。
  - **Pack 5（开关、无条件修复与 5 个 `//fd_*` GM 命令）**：时装分解解锁、摆摊 13 格扩展与时装摆摊开关、街头争霸开关、攻城复仇入场条件、势力战雕像排名 DB 加载（`d_guild.power_war_statue_ranker`，含跨线程 `pthread_mutex_t` 保护）、阶梯通关奖励 (`0x29f333`)、魔盒/售货机黑钻门禁（`NOTI 0xE9`），以及 `//fd_tod reload`、`//fd_ranker reload|set`、`//fd_ext reset`、`//fd_q reset`、`//fd_mail`（含 `slot >= 0` 守卫）。
  - **Pack 6（M6 线程安全加固与原生二开扩展）**：
    - 全部 3 个独立 MySQL 句柄统一采用 RAII `pthread_mutex_t` 互斥锁保护。
    - `myth.cfg` `[本地扩展]` 原生支持 `放行私网GeoIP` (`allow_private_geoip`)、`单次伤害上限` (`over_damage_limit`)、`最高等级上限` (`max_level_override`)、`经验倍率百分比` (`exp_rate_percent`)。
    - 新增 `//fd_cfg [reload]`（**零重启实时热重载 `myth.cfg`** 并回显实时引擎阈值）与 `//fd_exp <delta>` 两个 GM 调试命令。

---

## 目录结构

```text
.
├── README_70s2n.md                                # 本说明文档
├── remake/source/DNFServer/GameServer/Game/
│   └── Myth70s2n/                                 # 70s2n 原生 C++ 复刻与二开扩展模块
│       ├── MythConfig.{h,cpp}                     # myth.cfg 解析、默认值重置与热重载
│       ├── MythPack2.{h,cpp}                      # 复古技能窗口 / 装备镶嵌 / 时装孔屏蔽
│       ├── MythPack3.{h,cpp}                      # 英雄级 / 勇者 / 练习 / fd.charac_ex / 增量 SP
│       ├── MythPack4NpcFavor.{h,cpp}              # 原生 NPC 好感度系统
│       └── MythPack5FixesAndGm.{h,cpp}            # 开关修复、雕像加载与 //fd_* GM 命令
├── docs/70s2n_parity/                             # 全阶段架构分析、差异矩阵、路线图与验收手册
│   ├── 01_rednf源码全景分析.md
│   ├── 02_1031与70s2n协议及功能差异矩阵.md
│   ├── 03_本地搭建与分阶段1比1复刻路线图.md
│   └── 04_M0至M6全量1比1复刻验收与二开指南.md
└── tools/70s2n_local/                             # 本地运维控制、客户端配置与 M1-M6 自动化回归工具
    ├── rednf_ctl.sh                               # 17 守护进程启停控制（含 SIGUSR2 优雅存盘退出）
    ├── myth.cfg.example                           # 70s2n 1:1 默认配置 + [本地扩展] 示例
    ├── dnf_cipher_helper.cpp                      # 协议测试用 14 算法 Cipher 辅助源码
    ├── proto_smoke.py                             # M1 Bridge/Channel/Game 协议冒烟脚本
    ├── test_m2_dual_sync.py                       # M2 双开城镇同步/移动/聊天验证
    ├── test_m3_pack2.py                           # M3 复古技能/镶嵌/商城/多封邮件验证
    ├── test_m4_pack3.py                           # M4 charac_ex/英雄级/练习/组队进图验证
    ├── test_m5_pack4_5.py                         # M5 NPC 好感度/黑钻门禁/5 个 //fd_* 验证
    ├── test_m6_hardening_and_ext.py               # M6 加固边界与 myth.cfg 热重载扩展验证
    ├── launch_local_client.py                     # 本地 RSA-2048 Token 签发与客户端直启脚本
    ├── setup_test_client.ps1                      # 独立测试客户端隔离部署脚本
    ├── setup_local_launcher.py                    # 本地化登录器 RSA 替换与配置生成工具
    ├── run_full_m1_to_m6_regression.ps1           # 一键 M1→M6 全量回归验收脚本
    └── verify_client_untouched.ps1                # 原始客户端零修改 SHA-256 完整性校验
```

---

## 快速构建与本地运行

### 1. 环境准备（Debian 13 `trixie` x86_64 + 32-bit 交叉工具链）

```bash
# 安装 32 位交叉编译与 MySQL 依赖并引导 toolchains
./toolchains/bootstrap.sh
```

### 2. 增量构建 `df_game_r`（单模块改动通常 5–35 秒）

```bash
cmake --build remake/build/game -j$(nproc)
# 产物：remake/build/game/df_game_r
```

> 所有 70s2n 修改均严格包裹在 `#if !remake_verify` 守卫中，不影响上游 `remake_verify` 二进制对齐验证模式。

### 3. 本地部署与启停（使用 `SIGUSR2` 优雅保存退出）

```bash
# 将 tools/70s2n_local/myth.cfg.example 复制为运行目录 game/myth.cfg
cp tools/70s2n_local/myth.cfg.example /opt/rednf_runtime/neople/game/myth.cfg

# 启动 / 查看状态 / 优雅重启游戏服 / 全停
/opt/rednf_runtime/rednf_ctl.sh start
/opt/rednf_runtime/rednf_ctl.sh status
/opt/rednf_runtime/rednf_ctl.sh restart-game
/opt/rednf_runtime/rednf_ctl.sh stop
```

### 4. 本地二次开发（免重启热重载示例）

编辑运行目录 `myth.cfg` 中的 `[本地扩展]`：

```ini
[本地扩展]
放行私网GeoIP=1
单次伤害上限=9999999
最高等级上限=75
经验倍率百分比=200
```

在游戏内以 GM 账号发送 `//fd_cfg reload` 即可实时热重载生效（无需重启 `df_game_r`），发送 `//fd_cfg` 可随时查询当前实时生效的引擎上限与开关状态。

### 5. 运行自动化回归验证

先配置本地环境变量（不将任何数据库密码或密钥写入脚本）：

```powershell
$env:REDNF_MYSQL_ROOT_PASS = "<你的本地MySQL_root密码>"
$env:REDNF_DB_PASS         = "<你的本地游戏DB密码>"
$env:REDNF_SSH_KEY         = "<你的本地VM_SSH私钥路径>"

# 运行 M1→M6 全量回归（约 3 分钟）
powershell -ExecutionPolicy Bypass -File tools/70s2n_local/run_full_m1_to_m6_regression.ps1 -VmIp 192.168.200.100
```

---

## 资产与安全说明

本仓库**仅包含开源服务端源码、复刻补丁、文档与自动化测试脚本**，**不包含**任何专有资源或敏感凭证：
- 不含 `Script.pvf`、`*.NPK`、客户端二进制（`*.exe` / `*.dll`）或编译产物（`df_*_r` / `*.so` / `*.vmdk`）；
- 不含任何 RSA 私钥（`privatekey.pem`）、`Conn_server.ini`、数据库转储或真实服务器 IP/口令。

详细的环境搭建、数据库 Schema/SP/Trigger 初始化、客户端本地隔离部署以及二次开发入口说明，请参阅 [`docs/70s2n_parity/04_M0至M6全量1比1复刻验收与二开指南.md`](docs/70s2n_parity/04_M0至M6全量1比1复刻验收与二开指南.md)。
