#ifndef MYTH70S2N_CONFIG_H_
#define MYTH70S2N_CONFIG_H_

#include <string>

namespace Myth70s2n
{

struct Config
{
    // [服务端功能] —— 11 项 70s2n myth.cfg 1:1 开关
    bool enableHeroDifficulty;       // 英雄级开启 (default: 1)
    bool enableRetroSkillWindow;     // 复古技能窗口开启 (default: 1)
    bool enableEquipJewel;           // 装备镶嵌开启 (default: 1)
    bool suppressAvatarJewelSocket;  // 屏蔽时装镶嵌孔开启 (default: 1)
    bool enableNpcFavor;             // 好感度开启 (default: 1)
    bool enableCharacBaseStat;       // 角色基础属性开启 (default: 1)
    bool enableChampionMode;         // 勇者模式开启 (default: 1)
    bool enableAvatarPrivateStore;   // 解除时装摆摊限制开启 (default: 0)
    bool enablePracticeMode;         // 练习模式开启 (default: 1)
    bool enableStreetPvp;            // 街头争霸开启 (default: 1)
    bool expandPrivateStoreSlots;    // 摆摊格子扩展开启 (default: 0)

    // [本地扩展] —— 面向本地开发与后续二开的原生扩展项
    bool allowPrivateGeoIP;          // 放行私网GeoIP (default: 1)
    unsigned int overDamageLimit;    // 单次伤害上限 (0 = 保持原版 700000)
    int maxLevelOverride;            // 最高等级上限 (0 = 保持原版)
    int expRatePercent;              // 经验倍率百分比 (100 = 保持原版 1.0x)

    bool loaded;
    std::string configPath;

    Config();
    void ResetDefaults();
    static Config& Get();
    bool Load(const char* path = "./myth.cfg");
    void DumpToStdout() const;
};

}  // namespace Myth70s2n

#endif  // MYTH70S2N_CONFIG_H_
