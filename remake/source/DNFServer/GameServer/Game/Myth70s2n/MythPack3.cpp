#include "MythPack3.h"

#include "../CDataManager.h"
#include "../CDungeon.h"
#include "../CEnvironment.h"
#include "../CParty.h"
#include "../CUser.h"
#include "../CUserCharacInfo.h"
#include "../Dispatchers.h"
#include "../GlobalData.h"
#include "../Inven_Item.h"
#include "../MySQL.h"
#include "../PacketGuard.h"
#include "../PacketTypes.h"
#include "../SkillSlot.h"

#include <pthread.h>
#include <stdio.h>
#include <string.h>
#include <vector>

namespace Myth70s2n
{

namespace
{

// Dedicated main-thread MySQL handle to the `fd` database (mirrors libmyth.so
// mysql_fd so we never race with DBThread handles in GlobalData::s_db_mgr).
pthread_mutex_t s_fdDbMutex = PTHREAD_MUTEX_INITIALIZER;
struct ScopedFdLock {
    pthread_mutex_t* m;
    explicit ScopedFdLock(pthread_mutex_t* mtx) : m(mtx) { pthread_mutex_lock(m); }
    ~ScopedFdLock() { pthread_mutex_unlock(m); }
};
MySQL* s_mysqlFd = NULL;
bool   s_mysqlFdTriedInit = false;

// Real SP-per-level table captured from importSpPerLevelReferenceTable
// (0-indexed: s_spTable[level - 1] = SP for level `level`).
std::vector<int> s_spTable;

MySQL* EnsureFdDb()
{
    if (s_mysqlFd != NULL)
    {
        if (s_mysqlFd->ping() == 0)
            return s_mysqlFd;
        s_mysqlFd->close();
        delete s_mysqlFd;
        s_mysqlFd = NULL;
    }

    CEnvironment* env = G_CEnvironment();
    if (env == NULL)
        return NULL;

    std::map<ENUM_DB_HANDLE_IDX, STDBConnInfo>::iterator it =
        env->m_dbConnInfo.find(DB_HANDLE_2);
    if (it == env->m_dbConnInfo.end())
        return NULL;

    STDBConnInfo& ci = it->second;
    MySQL* db = new MySQL();
    if (!db->init())
    {
        delete db;
        return NULL;
    }
    db->set_reconnect_option();

    char host[0x20];
    char user[0x20];
    char pass[0x20];
    char dbName[0x20];
    strncpy(host, ci.m_host, sizeof(host) - 1);
    host[sizeof(host) - 1] = '\0';
    strncpy(user, ci.m_user, sizeof(user) - 1);
    user[sizeof(user) - 1] = '\0';
    strncpy(pass, ci.m_pass, sizeof(pass) - 1);
    pass[sizeof(pass) - 1] = '\0';
    strncpy(dbName, "fd", sizeof(dbName) - 1);
    dbName[sizeof(dbName) - 1] = '\0';

    if (!db->open(host, ci.m_port, dbName, user, pass))
    {
        // Try opening taiwan_cain first to ensure `fd` schema + table exist.
        char fallbackDb[0x20];
        strncpy(fallbackDb, ci.m_db, sizeof(fallbackDb) - 1);
        fallbackDb[sizeof(fallbackDb) - 1] = '\0';
        if (db->open(host, ci.m_port, fallbackDb, user, pass))
        {
            db->set_query("CREATE DATABASE IF NOT EXISTS `fd` DEFAULT CHARSET=utf8");
            db->exec(false);
            db->set_query(
                "CREATE TABLE IF NOT EXISTS `fd`.`charac_ex` ("
                "`charac_no` int(11) NOT NULL,"
                "`ex_data` blob NOT NULL,"
                "`flag` tinyint(4) NOT NULL DEFAULT '0',"
                "PRIMARY KEY (`charac_no`)"
                ") ENGINE=InnoDB DEFAULT CHARSET=utf8");
            db->exec(false);
            db->close();
        }
        if (!db->init() || !db->open(host, ci.m_port, dbName, user, pass))
        {
            if (!s_mysqlFdTriedInit)
            {
                fprintf(stderr, "[MythPack3] WARN: failed to open MySQL `fd` on %s:%u\n",
                        host, ci.m_port);
                s_mysqlFdTriedInit = true;
            }
            delete db;
            return NULL;
        }
        db->set_reconnect_option();
    }

    if (!s_mysqlFdTriedInit)
    {
        db->set_query(
            "CREATE TABLE IF NOT EXISTS `fd`.`charac_ex` ("
            "`charac_no` int(11) NOT NULL,"
            "`ex_data` blob NOT NULL,"
            "`flag` tinyint(4) NOT NULL DEFAULT '0',"
            "PRIMARY KEY (`charac_no`)"
            ") ENGINE=InnoDB DEFAULT CHARSET=utf8");
        db->exec(false);
        s_mysqlFdTriedInit = true;
    }

    s_mysqlFd = db;
    return s_mysqlFd;
}

void RechangeExp(CUser* user, int type, int delta)
{
    if (user == NULL || delta == 0)
        return;

    int pktType = 0;
    if (type == 0)
    {
        user->gain_sp(delta);
        user->history_log_sp(-1, delta, static_cast<eSPAddReason>(1));
        pktType = 0;
    }
    else if (type == 1)
    {
        user->gain_sfp(delta);
        user->history_log_sfp(-1, delta, static_cast<eSPAddReason>(1));
        pktType = 0x11;
    }
    else
    {
        return;
    }

    PacketGuard pkt;
    pkt.put_header(1, 0x20);
    pkt.put_byte(1);
    pkt.put_short(-1);
    pkt.put_byte(pktType);
    pkt.put_int(delta);
    pkt.put_short(0);
    pkt.put_short(0);
    pkt.finalize(true);
    user->Send(pkt);
}

void CheckExpSpByLevel(CUser* user, int newExp, unsigned char level, int oldExp)
{
    if (user == NULL || oldExp >= newExp)
        return;
    if (level == 0 || static_cast<size_t>(level) > s_spTable.size())
        return;

    CDataManager* dm = G_CDataManager();
    if (dm == NULL)
        return;

    unsigned int minExp = static_cast<unsigned int>(dm->get_level_exp(level));
    if (minExp > static_cast<unsigned int>(oldExp))
        return;

    unsigned int maxExp = static_cast<unsigned int>(dm->get_level_exp(level + 1));
    int lvlSp = s_spTable[level - 1];
    if (lvlSp == 0 || maxExp == minExp)
        return;

    int oldSp = 0;
    if (static_cast<unsigned int>(oldExp) != minExp)
    {
        double ratio = static_cast<double>(static_cast<unsigned int>(oldExp) - minExp) /
                       static_cast<double>(maxExp - minExp);
        oldSp = static_cast<int>(ratio * static_cast<double>(lvlSp));
    }

    int newSp = 0;
    if (static_cast<unsigned int>(newExp) == maxExp)
    {
        newSp = lvlSp;
    }
    else if (static_cast<unsigned int>(newExp) != minExp)
    {
        double ratio = static_cast<double>(static_cast<unsigned int>(newExp) - minExp) /
                       static_cast<double>(maxExp - minExp);
        newSp = static_cast<int>(ratio * static_cast<double>(lvlSp));
    }
    else
    {
        return;
    }

    int delta = newSp - oldSp;
    if (delta != 0)
        RechangeExp(user, 0, delta);
}

} // anonymous namespace

// ============================================================================
// 1. Heroic Difficulty (enableHeroDifficulty) — CParty::DungeonPermission
// ============================================================================
void HandleDungeonPermissionHeroic(CParty* party, int rankPoint)
{
    if (party == NULL)
        return;

    const int dungeonIdx = party->m_battleField.m_dungeonIndex;
    CDataManager* dm = G_CDataManager();
    if (dm == NULL)
        return;

    CDungeon* dungeon = dm->find_dungeon(dungeonIdx);
    if (dungeon == NULL)
        return;

    const int minLevel = dungeon->get_min_level();
    for (int i = 0; i < 4; ++i)
    {
        if (!party->_checkValidUser(i))
            continue;

        CUser* member = party->m_member[i].m_pUser;
        if (member == NULL || member->get_charac_level() < minLevel)
            continue;

        const short curDiff = static_cast<short>(party->m_battleField.get_dungeon_diff());
        int unlockDiff = 0;

        // Exact thresholds from libmyth.so hookCParty__DungeonPermission:
        //   diff 0 -> dm+0x5138 = m_rankLevel[6] -> unlock diff 1
        //   diff 1 -> dm+0x5134 = m_rankLevel[4] -> unlock diff 2
        //   diff 2 -> dm+0x5130 = m_rankLevel[2] -> unlock diff 3
        //   (diff 4 Heroic is unlocked via CUser::quest_reward)
        if (curDiff == 0)
        {
            if (static_cast<int>(dm->m_rankSystem.m_dungeonRank.m_rankLevel[6]) <= rankPoint)
                unlockDiff = 1;
        }
        else if (curDiff == 1)
        {
            if (static_cast<int>(dm->m_rankSystem.m_dungeonRank.m_rankLevel[4]) <= rankPoint)
                unlockDiff = 2;
        }
        else if (curDiff == 2)
        {
            if (static_cast<int>(dm->m_rankSystem.m_dungeonRank.m_rankLevel[2]) <= rankPoint)
                unlockDiff = 3;
        }

        if (unlockDiff > 0 && member->AddDungeonClear(dungeonIdx, unlockDiff))
        {
            PacketGuard pkt;
            pkt.put_header(0, 5);
            pkt.put_short(1);
            pkt.put_short(dungeonIdx);
            pkt.put_short(static_cast<int>(curDiff) + 1);
            pkt.finalize(true);
            member->Send(pkt);
        }
    }
}

// ============================================================================
// 2. Champion / Otherverse Mode (enableChampionMode)
// ============================================================================
void OnSelectDungeonBefore(CUser* user, MSG_SELECT_DUNGEON& req)
{
    if (user == NULL)
        return;

    CParty* party = static_cast<CParty*>(user->GetParty());
    if (party == NULL)
        return;

    const unsigned short dungeonIdx = static_cast<unsigned short>(req.m_dungeonIdx);
    // Dungeons 62..67 (0x3e..0x43): Otherverse / Champion dungeons
    if (dungeonIdx < 0x3e || dungeonIdx > 0x43)
        return;

    if (dungeonIdx > 0x40)
    {
        // 65..67: reset standard dimension level so setStandardDimensionLevel recomputes
        party->m_battleField.m_standardDimensionLevel = 0;
        return;
    }

    // 62..64: compute standard dimension level first, then clamp by mode byte
    const unsigned char modeFlag = static_cast<unsigned char>(req.m_field10);
    party->m_battleField.m_standardDimensionLevel = 0;
    party->setStandardDimensionLevel(NULL);

    int stdLvl = party->m_battleField.m_standardDimensionLevel;
    if (modeFlag != 0)
    {
        if (stdLvl <= 64)
            stdLvl = 65;
    }
    else
    {
        if (stdLvl > 64)
            stdLvl = 64;
        else if (stdLvl <= 59)
            stdLvl = 60;
    }
    party->m_battleField.m_standardDimensionLevel = stdLvl;
    req.m_field10 = 0;
}

// ============================================================================
// 3. SP Table & Incremental Exp-to-SP (enableCharacBaseStat)
// ============================================================================
void RecordSpTableEntry(int value)
{
    s_spTable.push_back(value);
}

int GetCurExpSp(CUser* user)
{
    if (user == NULL)
        return 0;

    const unsigned char level = static_cast<unsigned char>(user->get_charac_level());
    if (level == 0 || static_cast<size_t>(level) > s_spTable.size())
        return 0;

    CDataManager* dm = G_CDataManager();
    if (dm == NULL)
        return 0;

    const unsigned int nextExp = static_cast<unsigned int>(dm->get_level_exp(level + 1));
    const unsigned int minExp  = static_cast<unsigned int>(dm->get_level_exp(level));
    const unsigned int curExp  = static_cast<unsigned int>(user->get_charac_exp());
    const int lvlSp = s_spTable[level - 1];

    if (lvlSp == 0 || curExp <= minExp || nextExp <= minExp)
        return 0;

    const double ratio = static_cast<double>(curExp - minExp) /
                         static_cast<double>(nextExp - minExp);
    return static_cast<int>(ratio * static_cast<double>(lvlSp));
}

void OnCheckLevelUpBefore(CUser* user, int expAdd)
{
    if (user == NULL || expAdd <= 0 || s_spTable.empty())
        return;

    CDataManager* dm = G_CDataManager();
    if (dm == NULL)
        return;

    unsigned char lvl = static_cast<unsigned char>(user->get_charac_level());
    // MYTH70S2N_M6_SP_MAX_LEVEL
    const int maxLvl = (Config::Get().maxLevelOverride > 0)
                           ? Config::Get().maxLevelOverride
                           : 85;
    if (lvl == 0 || static_cast<int>(lvl) >= maxLvl)
        return;

    const int curExp = user->get_charac_exp();
    const int targetExp = curExp + expAdd;
    int nextMaxExp = dm->get_level_exp(lvl + 1);

    if (static_cast<unsigned int>(nextMaxExp) >= static_cast<unsigned int>(targetExp))
    {
        if (curExp < targetExp)
            CheckExpSpByLevel(user, targetExp, lvl, curExp);
        return;
    }

    if (curExp < nextMaxExp)
        CheckExpSpByLevel(user, nextMaxExp, lvl, curExp);

    int prevMax = nextMaxExp;
    while (static_cast<int>(lvl) < maxLvl)
    {
        ++lvl;
        int curNextMax = dm->get_level_exp(lvl + 1);
        if (curNextMax <= prevMax)
            break;
        if (static_cast<unsigned int>(targetExp) <= static_cast<unsigned int>(curNextMax))
            break;
        CheckExpSpByLevel(user, curNextMax, lvl, prevMax);
        prevMax = curNextMax;
    }

    if (targetExp > prevMax)
        CheckExpSpByLevel(user, targetExp, lvl, prevMax);
}

void OnSetCurCharacExpBefore(CUserCharacInfo* info, int newExp)
{
    if (info == NULL || s_spTable.empty())
        return;
    CUser* user = static_cast<CUser*>(info);
    const int oldExp = user->get_charac_exp();
    if (oldExp < newExp)
    {
        const unsigned char lvl = static_cast<unsigned char>(user->get_charac_level());
        CheckExpSpByLevel(user, newExp, lvl, oldExp);
    }
}

// ============================================================================
// 4. fd.charac_ex 48B BLOB Persistence & Base Stat Books
// ============================================================================
int GetCharacExData(int characNo, unsigned char* outBuf, int bufLen)
{
    if (outBuf == NULL || bufLen < 0x30)
        return 0;

    ScopedFdLock fdLock(&s_fdDbMutex); // get
    MySQL* db = EnsureFdDb();
    if (db == NULL)
        return 0;

    db->set_query("select ex_data from charac_ex where charac_no=%d;", characNo);
    if (!db->exec(true))
        return 0;

    if (db->get_n_rows() == 0)
    {
        db->set_query("insert into charac_ex (charac_no,ex_data) values(%d,'');", characNo);
        db->exec(true);
        return 0;
    }

    if (!db->fetch())
        return 0;

    if (!db->get_binary(0, outBuf, bufLen))
        return 0;
    const int binLen = db->get_binary_length(0);
    return (binLen > bufLen) ? bufLen : binLen;
}

bool SaveCharacExData(int characNo, const unsigned char* data, int len)
{
    if (data == NULL || len <= 0)
        return false;

    ScopedFdLock fdLock(&s_fdDbMutex); // save
    MySQL* db = EnsureFdDb();
    if (db == NULL)
        return false;

    char* escaped = db->blob_to_str(0, const_cast<unsigned char*>(data), len);
    if (escaped == NULL)
        return false;

    db->set_query("upDate charac_ex set ex_data='%s' where charac_no=%d", escaped, characNo);
    if (!db->exec(true))
        return false;

    if (db->getAffectedRowCount() == 0)
    {
        db->set_query("insert ignore into charac_ex (charac_no,ex_data) values(%d,'');", characNo);
        db->exec(true);
        db->set_query("upDate charac_ex set ex_data='%s' where charac_no=%d", escaped, characNo);
        if (!db->exec(true))
            return false;
    }
    return true;
}

void OnIncreaseStatusAfter(CUser* user, unsigned int itemIdx)
{
    if (user == NULL)
        return;

    const bool isBook =
        (itemIdx == 0x407 || itemIdx == 0x40e ||
         itemIdx == 0x4b4 || itemIdx == 0x4b5 ||
         (itemIdx >= 0x40f && itemIdx <= 0x416));
    if (!isBook)
        return;

    int ex[12];
    memset(ex, 0, sizeof(ex));
    const int characNo = user->getCurCharacNo();
    GetCharacExData(characNo, reinterpret_cast<unsigned char*>(ex), sizeof(ex));

    if (itemIdx == 0x407)
    {
        ex[0] += 5;
        ex[1] += 5;
    }
    else if (itemIdx == 0x40e)
    {
        ex[0] += 20;
        ex[1] += 20;
    }
    else if (itemIdx == 0x4b4)
    {
        ex[2] += 1;
        ex[3] += 1;
    }
    else if (itemIdx == 0x4b5)
    {
        ex[2] += 5;
        ex[3] += 5;
    }
    else if (itemIdx >= 0x40f && itemIdx <= 0x416)
    {
        ex[4 + (itemIdx - 0x40f)] += 1;
    }

    SaveCharacExData(characNo, reinterpret_cast<const unsigned char*>(ex), sizeof(ex));
}

void OnAdjustCharacStatAfter(CUser* user)
{
    if (user == NULL)
        return;

    int ex[12];
    memset(ex, 0, sizeof(ex));
    const int readLen = GetCharacExData(
        user->getCurCharacNo(),
        reinterpret_cast<unsigned char*>(ex),
        sizeof(ex));
    if (readLen != static_cast<int>(sizeof(ex)))
        return;

    _Additioal_info* info =
        static_cast<_Additioal_info*>(user->getCurCharacAddInfoRefW());
    if (info == NULL)
        return;

    // Exact multipliers from libmyth.so hookCUser__adjust_charac_stat @ 0xe6bd0:
    info->m_field08 += static_cast<unsigned short>(ex[4] * 50);   // +0x08 STR
    info->m_field0c += static_cast<unsigned short>(ex[5] * 50);   // +0x0c INT
    info->m_field0a += static_cast<unsigned short>(ex[6] * 50);   // +0x0a VIT
    info->m_field0e += static_cast<unsigned short>(ex[7] * 50);   // +0x0e SPR
    info->m_field00 += ex[8] * 250;                               // +0x00 MaxHP
    info->m_field04 += ex[9] * 250;                               // +0x04 MaxMP
    info->m_field42 += ex[10] * 10;                               // +0x42 Weight/Speed
    const unsigned short elemBonus = static_cast<unsigned short>(ex[11] * 10);
    info->m_field10[0] += elemBonus;
    info->m_field10[1] += elemBonus;
    info->m_field10[2] += elemBonus;
    info->m_field10[3] += elemBonus;
}

void ResetSkillPoint(CUser* user, int kind)
{
    if (user == NULL)
        return;

    const int level = static_cast<unsigned char>(user->get_charac_level());
    if (level == 0)
        return;

    int ex[12];
    memset(ex, 0, sizeof(ex));
    int sp = 0;
    const int kIdx = kind;
    if (GetCharacExData(user->getCurCharacNo(),
                        reinterpret_cast<unsigned char*>(ex),
                        sizeof(ex)) == static_cast<int>(sizeof(ex)) &&
        kIdx >= 0 && kIdx < 12)
    {
        sp = ex[kIdx];
    }

    const int limit = level - 1;
    for (int i = 0; i < limit && i < static_cast<int>(s_spTable.size()); ++i)
    {
        sp += s_spTable[i];
    }
    sp += GetCurExpSp(user);

    reinterpret_cast<SkillSlot*>(user->getCurCharacSkillW())
        ->set_remain_sp_at_index(sp, static_cast<ENUM_SKILL_TREE_KIND>(kind));
}

void ResetSFPoint(CUser* user, int kind)
{
    if (user == NULL)
        return;

    const int level = static_cast<unsigned char>(user->get_charac_level());
    if (level <= 47)
        return;
    if (kind <= 1)
        return;

    int ex[12];
    memset(ex, 0, sizeof(ex));
    int bonus = 0;
    const int kIdx = kind;
    if (GetCharacExData(user->getCurCharacNo(),
                        reinterpret_cast<unsigned char*>(ex),
                        sizeof(ex)) == static_cast<int>(sizeof(ex)) &&
        kIdx >= 0 && kIdx < 12)
    {
        bonus = ex[kIdx];
    }

    int newPoint = bonus + level - 49;
    if (newPoint < 0)
        newPoint = 0;

    reinterpret_cast<SkillSlot*>(user->getCurCharacSkillW())
        ->set_remain_sfp_at_index(newPoint, static_cast<ENUM_SKILL_TREE_KIND>(kind));
}

void CharacExReset(CUser* user, bool force)
{
    if (user == NULL)
        return;

    const int characNo = user->getCurCharacNo();
    MySQL* db = EnsureFdDb();
    if (db == NULL)
        return;

    if (!force)
    {
        int flag = 0;
        db->set_query("seLect flag from charac_ex where charac_no=%d;", characNo);
        if (db->exec(true) && db->get_n_rows() == 1 && db->fetch())
        {
            db->get_int(0, flag);
        }
        if (flag == 0)
            return;

        db->set_query("upDate charac_ex set flag='%d' where charac_no=%d", 0, characNo);
        db->exec(true);
    }

    std::vector<int> bookIds;
    bookIds.push_back(0x407);
    bookIds.push_back(0x40e);
    bookIds.push_back(0x4b4);
    bookIds.push_back(0x4b5);
    for (int id = 0x40f; id <= 0x416; ++id)
        bookIds.push_back(id);

    std::vector<std::pair<int, int> > invenCounts;
    user->count_specific_items(bookIds, invenCounts);

    std::vector<std::pair<int, int> > questRewards;
    user->getCurCharacQuestR()->m_cleared.enumQuestClear(
        &CUser::_fnStatQuestClear, user, &bookIds, &questRewards);

    user->complete_reward_list(questRewards, invenCounts);

    int ex[12];
    memset(ex, 0, sizeof(ex));
    for (size_t i = 0; i < questRewards.size(); ++i)
    {
        const int id  = questRewards[i].first;
        const int cnt = questRewards[i].second;
        if (id == 0x407)
        {
            ex[0] += cnt * 5;
            ex[1] += cnt * 5;
        }
        else if (id == 0x40e)
        {
            ex[0] += cnt * 20;
            ex[1] += cnt * 20;
        }
        else if (id == 0x4b4)
        {
            ex[2] += cnt;
            ex[3] += cnt;
        }
        else if (id == 0x4b5)
        {
            ex[2] += cnt * 5;
            ex[3] += cnt * 5;
        }
        else if (id >= 0x40f && id <= 0x416)
        {
            ex[4 + (id - 0x40f)] = cnt;
        }
    }

    SaveCharacExData(characNo, reinterpret_cast<const unsigned char*>(ex), sizeof(ex));

    user->adjust_charac_stat();

    stSkillInit initParam;
    memset(&initParam, 0, sizeof(initParam));
    Dispatcher_SkillInit skillInit;
    initParam.m_8 = 0;
    skillInit.process_skill_init(user, initParam);
    initParam.m_8 = 1;
    skillInit.process_skill_init(user, initParam);

    user->SendNotiPacket(static_cast<CUser::eSendTarget>(0),
                         static_cast<ENUM_NOTIPACKET>(2), 0);
    user->send_skill_info();
    user->SendNotiPacket(static_cast<CUser::eSendTarget>(1),
                         static_cast<ENUM_NOTIPACKET>(2), 1);
}

void OnSelectCharacterAfter(CUser* user)
{
    if (user == NULL)
        return;
    if (Config::Get().enableCharacBaseStat)
    {
        CharacExReset(user, false);
    }
}

} // namespace Myth70s2n
