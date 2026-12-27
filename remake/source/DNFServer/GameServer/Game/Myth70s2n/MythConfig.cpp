#include "MythConfig.h"

#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <string>

namespace Myth70s2n
{

namespace
{

std::string Trim(const std::string& s)
{
    size_t b = 0;
    while (b < s.size() && (s[b] == ' ' || s[b] == '\t' || s[b] == '\r' || s[b] == '\n'))
        ++b;
    size_t e = s.size();
    while (e > b && (s[e - 1] == ' ' || s[e - 1] == '\t' || s[e - 1] == '\r' || s[e - 1] == '\n'))
        --e;
    return s.substr(b, e - b);
}

void StripUtf8Bom(std::string& s)
{
    if (s.size() >= 3 &&
        static_cast<unsigned char>(s[0]) == 0xEF &&
        static_cast<unsigned char>(s[1]) == 0xBB &&
        static_cast<unsigned char>(s[2]) == 0xBF)
    {
        s.erase(0, 3);
    }
}

bool ParseBool(const std::string& v)
{
    if (v == "1" || v == "true" || v == "TRUE" || v == "yes" || v == "YES" || v == "on" || v == "ON")
        return true;
    return std::atoi(v.c_str()) != 0;
}

}  // namespace

Config::Config()
    : configPath("./myth.cfg")
{
    ResetDefaults();
}

void Config::ResetDefaults()
{
    enableHeroDifficulty = true;
    enableRetroSkillWindow = true;
    enableEquipJewel = true;
    suppressAvatarJewelSocket = true;
    enableNpcFavor = true;
    enableCharacBaseStat = true;
    enableChampionMode = true;
    enableAvatarPrivateStore = false;
    enablePracticeMode = true;
    enableStreetPvp = true;
    expandPrivateStoreSlots = false;
    allowPrivateGeoIP = true;
    overDamageLimit = 0;
    maxLevelOverride = 0;
    expRatePercent = 100;
    loaded = false;
}

Config& Config::Get()
{
    static Config instance;
    return instance;
}

bool Config::Load(const char* path)
{
    // Copy path before ResetDefaults() so self-reload (Load(configPath.c_str())) is safe.
    std::string targetPath = (path && path[0]) ? path : "./myth.cfg";
    ResetDefaults();
    configPath = targetPath;
    std::ifstream ifs(configPath.c_str());
    if (!ifs.is_open())
    {
        std::fprintf(stderr, "[Myth70s2n] %s not found; using 70s2n production defaults.\n",
                     configPath.c_str());
        loaded = false;
        DumpToStdout();
        return false;
    }

    std::string section;
    std::string line;
    bool firstLine = true;
    while (std::getline(ifs, line))
    {
        if (firstLine)
        {
            StripUtf8Bom(line);
            firstLine = false;
        }
        std::string t = Trim(line);
        if (t.empty() || t[0] == '#' || t[0] == ';')
            continue;
        if (t.size() >= 2 && t[0] == '[' && t[t.size() - 1] == ']')
        {
            section = Trim(t.substr(1, t.size() - 2));
            continue;
        }
        size_t eq = t.find('=');
        if (eq == std::string::npos)
            continue;
        std::string key = Trim(t.substr(0, eq));
        std::string val = Trim(t.substr(eq + 1));
        // Strip inline comments after value
        size_t cm = val.find_first_of("#;");
        if (cm != std::string::npos)
            val = Trim(val.substr(0, cm));

        if (key == "\xE8\x8B\xB1\xE9\x9B\x84\xE7\xBA\xA7\xE5\xBC\x80\xE5\x90\xAF" || key == "enable_hero_difficulty")
            enableHeroDifficulty = ParseBool(val);
        else if (key == "\xE5\xA4\x8D\xE5\x8F\xA4\xE6\x8A\x80\xE8\x83\xBD\xE7\xAA\x97\xE5\x8F\xA3\xE5\xBC\x80\xE5\x90\xAF" || key == "enable_retro_skill_window")
            enableRetroSkillWindow = ParseBool(val);
        else if (key == "\xE8\xA3\x85\xE5\xA4\x87\xE9\x95\xB6\xE5\xB5\x8C\xE5\xBC\x80\xE5\x90\xAF" || key == "enable_equip_jewel")
            enableEquipJewel = ParseBool(val);
        else if (key == "\xE5\xB1\x8F\xE8\x94\xBD\xE6\x97\xB6\xE8\xA3\x85\xE9\x95\xB6\xE5\xB5\x8C\xE5\xAD\x94\xE5\xBC\x80\xE5\x90\xAF" || key == "suppress_avatar_jewel_socket")
            suppressAvatarJewelSocket = ParseBool(val);
        else if (key == "\xE5\xA5\xBD\xE6\x84\x9F\xE5\xBA\xA6\xE5\xBC\x80\xE5\x90\xAF" || key == "enable_npc_favor")
            enableNpcFavor = ParseBool(val);
        else if (key == "\xE8\xA7\x92\xE8\x89\xB2\xE5\x9F\xBA\xE7\xA1\x80\xE5\xB1\x9E\xE6\x80\xA7\xE5\xBC\x80\xE5\x90\xAF" || key == "enable_charac_base_stat")
            enableCharacBaseStat = ParseBool(val);
        else if (key == "\xE5\x8B\x87\xE8\x80\x85\xE6\xA8\xA1\xE5\xBC\x8F\xE5\xBC\x80\xE5\x90\xAF" || key == "enable_champion_mode")
            enableChampionMode = ParseBool(val);
        else if (key == "\xE8\xA7\xA3\xE9\x99\xA4\xE6\x97\xB6\xE8\xA3\x85\xE6\x91\x86\xE6\x91\x8A\xE9\x99\x90\xE5\x88\xB6\xE5\xBC\x80\xE5\x90\xAF" || key == "enable_avatar_private_store")
            enableAvatarPrivateStore = ParseBool(val);
        else if (key == "\xE7\xBB\x83\xE4\xB9\xA0\xE6\xA8\xA1\xE5\xBC\x8F\xE5\xBC\x80\xE5\x90\xAF" || key == "enable_practice_mode")
            enablePracticeMode = ParseBool(val);
        else if (key == "\xE8\xA1\x97\xE5\xA4\xB4\xE4\xBA\x89\xE9\x9C\xB8\xE5\xBC\x80\xE5\x90\xAF" || key == "enable_street_pvp")
            enableStreetPvp = ParseBool(val);
        else if (key == "\xE6\x91\x86\xE6\x91\x8A\xE6\xA0\xBC\xE5\xAD\x90\xE6\x89\xA9\xE5\xB1\x95\xE5\xBC\x80\xE5\x90\xAF" || key == "expand_private_store_slots")
            expandPrivateStoreSlots = ParseBool(val);
        else if (key == "\xE6\x94\xBE\xE8\xA1\x8C\xE7\xA7\x81\xE7\xBD\x91GeoIP" || key == "allow_private_geoip")
            allowPrivateGeoIP = ParseBool(val);
        else if (key == "\xE5\x8D\x95\xE6\xAC\xA1\xE4\xBC\xA4\xE5\xAE\xB3\xE4\xB8\x8A\xE9\x99\x90" || key == "over_damage_limit")
            overDamageLimit = static_cast<unsigned int>(std::strtoul(val.c_str(), 0, 10));
        else if (key == "\xE6\x9C\x80\xE9\xAB\x98\xE7\xAD\x89\xE7\xBA\xA7\xE4\xB8\x8A\xE9\x99\x90" || key == "max_level_override")
            maxLevelOverride = std::atoi(val.c_str());
        else if (key == "\xE7\xBB\x8F\xE9\xAA\x8C\xE5\x80\x8D\xE7\x8E\x87\xE7\x99\xBE\xE5\x88\x86\xE6\xAF\x94" || key == "exp_rate_percent")
            expRatePercent = std::atoi(val.c_str());
    }

    loaded = true;
    DumpToStdout();
    return true;
}

void Config::DumpToStdout() const
{
    std::fprintf(stderr,
        "[Myth70s2n] Native 70s2n parity config (%s, loaded=%d): "
        "hero=%d retroSkill=%d equipJewel=%d noAvatarSocket=%d npcFavor=%d "
        "characStat=%d champion=%d avatarStall=%d practice=%d streetPvp=%d "
        "stall13=%d privGeoIP=%d dmgCap=%u maxLv=%d expRate=%d%%\n",
        configPath.c_str(), loaded ? 1 : 0,
        enableHeroDifficulty ? 1 : 0,
        enableRetroSkillWindow ? 1 : 0,
        enableEquipJewel ? 1 : 0,
        suppressAvatarJewelSocket ? 1 : 0,
        enableNpcFavor ? 1 : 0,
        enableCharacBaseStat ? 1 : 0,
        enableChampionMode ? 1 : 0,
        enableAvatarPrivateStore ? 1 : 0,
        enablePracticeMode ? 1 : 0,
        enableStreetPvp ? 1 : 0,
        expandPrivateStoreSlots ? 1 : 0,
        allowPrivateGeoIP ? 1 : 0,
        overDamageLimit,
        maxLevelOverride,
        expRatePercent);
}

}  // namespace Myth70s2n
