#include "MythPack5FixesAndGm.h"
#include "MythConfig.h"
#include "MythPack3.h"
#include "MythPack4NpcFavor.h"

#include "../CDataManager.h"
#include "../CEnvironment.h"
#include "../CGM_Manager.h"
#include "../CGuildServerProxy.h"
#include "../CHackLog_OverDamage.h"
#include "../CInventory.h"
#include "../CPowerManager.h"
#include "../CStreamGuard.h"
#include "../CUser.h"
#include "../CUserCharacInfo.h"
#include "../GlobalData.h"
#include "../Inven_Item.h"
#include "../MsgQueueMgr.h"
#include "../MySQL.h"
#include "../PacketBuf.h"
#include "../PacketGuard.h"

#include <pthread.h>
#include <stdio.h>
#include <string.h>

namespace Myth70s2n
{

namespace
{

// Dedicated MySQL handle to `d_guild` for power_war_statue_ranker
// (mirrors libmyth.so mysql_guild @ ebx+0x2a20).
// Thread-safety guard: s_mysqlGuild is shared between DB thread
// (W8LT_DBTask::dispatch_270) and Main thread (//fd_ranker set).
pthread_mutex_t s_guildDbMutex = PTHREAD_MUTEX_INITIALIZER;
struct ScopedGuildLock {
    pthread_mutex_t* m;
    explicit ScopedGuildLock(pthread_mutex_t* mtx) : m(mtx) { pthread_mutex_lock(m); }
    ~ScopedGuildLock() { pthread_mutex_unlock(m); }
};
MySQL* s_mysqlGuild = NULL;
bool   s_mysqlGuildWarned = false;

MySQL* EnsureGuildDb()
{
    if (s_mysqlGuild != NULL)
    {
        if (s_mysqlGuild->ping() == 0)
            return s_mysqlGuild;
        s_mysqlGuild->close();
        delete s_mysqlGuild;
        s_mysqlGuild = NULL;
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
    strncpy(host, ci.m_host, sizeof(host) - 1); host[sizeof(host) - 1] = '\0';
    strncpy(user, ci.m_user, sizeof(user) - 1); user[sizeof(user) - 1] = '\0';
    strncpy(pass, ci.m_pass, sizeof(pass) - 1); pass[sizeof(pass) - 1] = '\0';
    strncpy(dbName, "d_guild", sizeof(dbName) - 1); dbName[sizeof(dbName) - 1] = '\0';

    if (!db->open(host, ci.m_port, dbName, user, pass))
    {
        if (!s_mysqlGuildWarned)
        {
            fprintf(stderr, "[MythPack5] WARN: failed to open MySQL `d_guild` on %s:%u\n",
                    host, ci.m_port);
            s_mysqlGuildWarned = true;
        }
        delete db;
        return NULL;
    }

    s_mysqlGuild = db;
    return s_mysqlGuild;
}

bool GetRankerDataLocked(int rankers[3])
{
    rankers[0] = 0;
    rankers[1] = 0;
    rankers[2] = 0;

    MySQL* db = EnsureGuildDb();
    if (db == NULL)
        return false;

    db->set_query("SELECT * FROM `power_war_statue_ranker`");
    if (db->exec(true) && db->get_n_rows() == 1 && db->fetch())
    {
        if (db->get_int(1, rankers[0]) &&
            db->get_int(2, rankers[1]) &&
            db->get_int(3, rankers[2]))
        {
            return true;
        }
    }

    db->set_query(
        "insert into power_war_statue_ranker "
        "(server_id,first_ranker,second_ranker,third_ranker) values (0,0,0,0);");
    return db->exec(true);
}

bool GetRankerData(int rankers[3])
{
    ScopedGuildLock lock(&s_guildDbMutex);
    return GetRankerDataLocked(rankers);
}

bool UpdateRankerSlot(int pos, int characNo)
{
    ScopedGuildLock lock(&s_guildDbMutex);
    int rankers[3] = {0, 0, 0};
    if (!GetRankerDataLocked(rankers))
        return false;
    rankers[pos - 1] = characNo;
    MySQL* db = EnsureGuildDb();
    if (db == NULL)
        return false;
    db->set_query(
        "upDate power_war_statue_ranker set first_ranker=%d, second_ranker=%d, "
        "third_ranker=%d where server_id=0;",
        rankers[0], rankers[1], rankers[2]);
    return db->exec(true);
}

void SendClientMsgBox(CUser* user, const char* msg)
{
    if (user == NULL || msg == NULL)
        return;
    const int len = static_cast<int>(strlen(msg));
    PacketGuard pkt;
    pkt.put_header(0, 0xe9);
    pkt.put_byte(1);
    pkt.put_byte(0);
    pkt.put_int(len);
    pkt.put_str(const_cast<char*>(msg), len);
    pkt.put_byte(1);
    pkt.finalize(true);
    user->Send(pkt);
}

void AddItemCapped(CUser* user, int itemId, int addQty, int maxCap)
{
    if (user == NULL || addQty <= 0)
        return;
    if (addQty > maxCap)
        addQty = maxCap;

    if (G_CDataManager()->find_item(itemId) == NULL)
        return;

    Inven_Item existing;
    int slot = user->getCurCharacInvenR()->GetInvenData(itemId, existing);
    if (slot >= 0)
    {
        unsigned int curQty = static_cast<unsigned int>(existing.m_addInfo2);
        if (curQty >= static_cast<unsigned int>(maxCap))
            return;

        unsigned int newQty = curQty + static_cast<unsigned int>(addQty);
        int actualAdd = addQty;
        if (newQty > static_cast<unsigned int>(maxCap))
        {
            actualAdd = maxCap - static_cast<int>(curQty);
            newQty = static_cast<unsigned int>(maxCap);
        }

        user->m_historyLog.ItemAdd(
            static_cast<INVEN_TYPE>(1), actualAdd,
            static_cast<int>(existing.m_addInfo2), existing,
            static_cast<eItemAddReason>(0xd));
        existing.m_addInfo2 = static_cast<int>(newQty);
        user->getCurCharacInvenW()->update_item(
            static_cast<INVEN_TYPE>(1), slot, existing);
        user->SendUpdateItemList(
            static_cast<CUser::eSendTarget>(1), static_cast<ENUM_ITEMSPACE>(0), slot);
    }
    else
    {
        ENUM_ITEMSPACE outSpace = static_cast<ENUM_ITEMSPACE>(0);
        int newSlot = user->AddItem(
            itemId, addQty, static_cast<eItemAddReason>(6), outSpace, 0);
        if (newSlot >= 0)
        {
            user->SendUpdateItemList(
                static_cast<CUser::eSendTarget>(1), outSpace, newSlot);
        }
    }
}

} // anonymous namespace

// ============================================================================
// 1. Siege Revenge Condition (mirrors libmyth fixRevengeDungeonEnterCondition)
// ============================================================================
void FixRevengeDungeonEnterCondition(CUser* user, unsigned char attackCount)
{
    if (user == NULL)
        return;

    unsigned char revengeCount = 0;
    if (attackCount >= 5 && attackCount <= 9)
        revengeCount = 1;
    else if (attackCount >= 10 && attackCount <= 14)
        revengeCount = 2;
    else if (attackCount >= 15)
        revengeCount = 3;
    else
        return;

    user->SetCurRevengeDungeonCount(revengeCount);
    user->VillageAttack_DBUpdate();
}

// ============================================================================
// 2. DB_LoadPowerWarStatueRanker::dispatch (mirrors libmyth 0xe8170)
// ============================================================================
bool HandleLoadPowerWarStatueRanker(int userIdx, int slot, Stream* /*stream*/)
{
    int rankers[3] = {0, 0, 0};
    if (!GetRankerData(rankers))
        return false;

    Stream* ss = GlobalData::s_stream_pool->Acquire("DBThread.cpp", 0x1ee0);
    CStreamGuard sig(ss, true);
    sig << userIdx;
    sig << slot;
    sig << rankers[0];
    sig << rankers[1];
    sig << rankers[2];
    GlobalData::s_msgq_mgr->put(static_cast<MsgQueueMgr::QUEUE_IDX>(1), sig);
    return true;
}

// ============================================================================
// 3. CConditionEventManager::ProcessCheckStepUp (2/4/6/8/10 -> 0x29f333)
// ============================================================================
void OnProcessCheckStepUpAfter(CUser* user)
{
    if (user == NULL)
        return;

    const int clears = user->GetProperDungeonClearCount();
    if (clears >= 2 && clears <= 10 && (((1 << (clears - 2)) & 0x155) != 0))
    {
        AddItemCapped(user, 0x29f333, 1, 5);
    }
}

// ============================================================================
// 4. Dispatcher_UseVendingMachine::dispatch_sig (premium 0xc gate)
// ============================================================================
bool CheckVendingMachinePremiumBlock(CUser* user, PacketBuf& packet)
{
    if (user == NULL)
        return false;

    const int savedIdx = packet.get_index();
    unsigned long machineId = 0;
    unsigned long useType = 0;
    packet.get_int(machineId);
    packet.get_int(useType);
    packet.set_index(savedIdx);

    if (machineId == 1 && useType == 1 &&
        !user->isAffectedPremium(static_cast<ENUM_PREMIUM_TYPE>(0xc)))
    {
        // UTF-8: 非黑钻会员无法使用此设备！
        SendClientMsgBox(
            user,
            "\xe9\x9d\x9e\xe9\xbb\x91\xe9\x92\xbb\xe4\xbc\x9a\xe5\x91\x98"
            "\xe6\x97\xa0\xe6\xb3\x95\xe4\xbd\xbf\xe7\x94\xa8\xe6\xad\xa4"
            "\xe8\xae\xbe\xe5\xa4\x87\xef\xbc\x81");
        user->SendCmdErrorPacket(static_cast<ENUM_CMDPACKET>(0xda), 0x10);
        return true;
    }
    return false;
}

// ============================================================================
// 5. Dispatcher_New_Gmdebug_Command::dispatch_sig (5 //fd_* GM Commands)
// ============================================================================
bool TryHandleMythGmCommand(CUser* user, PacketBuf& packet)
{
    if (user == NULL)
        return false;
    if (!GlobalData::s_pGMAccounts_->isGM(user->get_acc_id()))
        return false;
    if (!user->isGMUser())
        return false;

    const int savedIdx = packet.get_index();
    unsigned long strLen = 0;
    char cmdLine[64];
    memset(cmdLine, 0, sizeof(cmdLine));
    packet.get_int(strLen);
    packet.get_str(cmdLine, sizeof(cmdLine) - 1, static_cast<int>(strLen));

    char verb[16];
    memset(verb, 0, sizeof(verb));
    if (sscanf(cmdLine, "//%15s", verb) != 1)
    {
        packet.set_index(savedIdx);
        return false;
    }

    // 1) //fd_tod reload
    if (strcmp(verb, "fd_tod") == 0)
    {
        char sub[16];
        int p1 = 0, p2 = 0;
        memset(sub, 0, sizeof(sub));
        if (sscanf(cmdLine, "//fd_tod %15s %d %d", sub, &p1, &p2) >= 1 &&
            strcmp(sub, "reload") == 0)
        {
            Stream* ss = GlobalData::s_stream_pool->Acquire("App.cpp", 0x1ee0);
            CStreamGuard sig(ss, true);
            sig << 0x277;
            sig << -1;
            GlobalData::s_msgq_mgr->put(static_cast<MsgQueueMgr::QUEUE_IDX>(2), sig);
            return true;
        }
        packet.set_index(savedIdx);
        return false;
    }

    // 2) //fd_ranker reload | //fd_ranker set <1..3> <charac_no>
    if (strcmp(verb, "fd_ranker") == 0)
    {
        char sub[16];
        int pos = 0, characNo = 0;
        memset(sub, 0, sizeof(sub));
        const int parsed = sscanf(cmdLine, "//fd_ranker %15s %d %d", sub, &pos, &characNo);
        if (parsed == 1 && strcmp(sub, "reload") == 0)
        {
            GlobalData::s_power_manager->ClearMVPInfo();
            GlobalData::s_power_manager->LoadRankerInfo();
            return true;
        }
        if (parsed == 3 && strcmp(sub, "set") == 0 && pos >= 1 && pos <= 3)
        {
            if (UpdateRankerSlot(pos, characNo))
            {
                GlobalData::s_power_manager->ClearMVPInfo();
                GlobalData::s_power_manager->LoadRankerInfo();
            }
            return true;
        }
        packet.set_index(savedIdx);
        return false;
    }

    // 3) //fd_ext reset
    if (strcmp(verb, "fd_ext") == 0)
    {
        char sub[16];
        memset(sub, 0, sizeof(sub));
        if (sscanf(cmdLine, "//fd_ext %15s", sub) == 1 && strcmp(sub, "reset") == 0)
        {
            CharacExReset(user, true);
            return true;
        }
        packet.set_index(savedIdx);
        return false;
    }

    // 4) //fd_q reset
    if (strcmp(verb, "fd_q") == 0)
    {
        char sub[16];
        memset(sub, 0, sizeof(sub));
        if (sscanf(cmdLine, "//fd_q %15s", sub) == 1 && strcmp(sub, "reset") == 0)
        {
            UserQuest* uq = user->getCurCharacQuestW();
            if (uq != NULL)
            {
                for (int qid = 0; qid < 0x752f; ++qid)
                {
                    uq->resetClearQuest(qid);
                }
            }
            return true;
        }
        packet.set_index(savedIdx);
        return false;
    }

    // 5) //fd_mail <itemId> <count> [sendByMailFlag]
    if (strcmp(verb, "fd_mail") == 0)
    {
        int itemId = 0, count = 0, useMail = 0;
        if (sscanf(cmdLine, "//fd_mail %d %d %d", &itemId, &count, &useMail) >= 2)
        {
            if (useMail != 0)
            {
                SendSingleItemMail(
                    user->getCurCharacNo(),
                    "\xe5\x9b\x9e\xe8\xb5\xa0\xe7\xa4\xbc\xe7\x89\xa9",
                    "Npc\xe5\x9b\x9e\xe8\xb5\xa0\xe7\xa4\xbc\xe7\x89\xa9\xe6\x97\xb6\xef\xbc\x8c"
                    "\xe8\x83\x8c\xe5\x8c\x85\xe7\xa9\xba\xe9\x97\xb4\xe4\xb8\x8d\xe8\xb6\xb3\xef\xbc\x8c"
                    "\xe4\xbd\xbf\xe7\x94\xa8\xe9\x82\xae\xe7\xae\xb1\xe5\x8f\x91\xe9\x80\x81\xef\xbc\x81",
                    0, itemId, count);
            }
            else
            {
                // MYTH70S2N_M6_FD_MAIL_SLOT_GUARD
                ENUM_ITEMSPACE outSpace = static_cast<ENUM_ITEMSPACE>(0);
                int slot = user->AddItem(
                    itemId, count, static_cast<eItemAddReason>(6), outSpace, 0);
                if (slot >= 0)
                {
                    user->SendUpdateItemList(
                        static_cast<CUser::eSendTarget>(1), outSpace, slot);
                }
            }
            return true;
        }
        packet.set_index(savedIdx);
        return false;
    }

    // 6) //fd_cfg [reload] (MYTH70S2N_M6_GM_FD_CFG: live myth.cfg hot-reload & engine cap query)
    if (strcmp(verb, "fd_cfg") == 0)
    {
        char sub[16];
        memset(sub, 0, sizeof(sub));
        const bool isReload = (sscanf(cmdLine, "//fd_cfg %15s", sub) == 1 &&
                               strcmp(sub, "reload") == 0);
        if (isReload)
        {
            Config::Get().Load(Config::Get().configPath.c_str());
        }
        const Config& c = Config::Get();
        const unsigned int liveDmgCap = CHackLog_OverDamage::GetDungeonLimitMaxDamage();
        const unsigned int liveTowerCap = CHackLog_OverDamage::GetDeathTowerLimitDamage();
        const unsigned int liveBossCap = CHackLog_OverDamage::GetBossTowerLimitDamage();
        const int liveMaxLv = (c.maxLevelOverride > 0) ? c.maxLevelOverride : 85;
        const int liveExpRate = (c.expRatePercent > 0) ? c.expRatePercent : 100;
        char msg[256];
        snprintf(msg, sizeof(msg),
            "[Myth70s2n] %s loaded=%d | dmgCap=%u(cfg=%u) tower=%u boss=%u | "
            "maxLv=%d(cfg=%d) expRate=%d%% | sw=%d%d%d%d%d%d%d%d%d%d%d",
            isReload ? "RELOAD" : "STATUS",
            c.loaded ? 1 : 0,
            liveDmgCap, c.overDamageLimit, liveTowerCap, liveBossCap,
            liveMaxLv, c.maxLevelOverride, liveExpRate,
            c.enableHeroDifficulty ? 1 : 0,
            c.enableRetroSkillWindow ? 1 : 0,
            c.enableEquipJewel ? 1 : 0,
            c.suppressAvatarJewelSocket ? 1 : 0,
            c.enableNpcFavor ? 1 : 0,
            c.enableCharacBaseStat ? 1 : 0,
            c.enableChampionMode ? 1 : 0,
            c.enableAvatarPrivateStore ? 1 : 0,
            c.enablePracticeMode ? 1 : 0,
            c.enableStreetPvp ? 1 : 0,
            c.expandPrivateStoreSlots ? 1 : 0);
        SendClientMsgBox(user, msg);
        return true;
    }

    // 7) //fd_exp <delta> (M6 native extensibility live exp-rate & max-level test)
    if (strcmp(verb, "fd_exp") == 0)
    {
        int delta = 0;
        if (sscanf(cmdLine, "//fd_exp %d", &delta) == 1 && delta > 0)
        {
            const int oldLv = user->get_charac_level();
            const int oldExp = user->get_charac_exp();
            int sp = 0, sfp = 0;
            const bool leveledUp = user->gain_exp_sp(
                delta, sp, sfp, static_cast<CUser::eExpAddReason>(0), 0, true);
            const int newLv = user->get_charac_level();
            const int newExp = user->get_charac_exp();
            char msg[192];
            snprintf(msg, sizeof(msg),
                "[Myth70s2n] fd_exp req=%d -> lv:%d->%d exp:%d->%d (+%d) lvlUp=%d",
                delta, oldLv, newLv, oldExp, newExp, newExp - oldExp, leveledUp ? 1 : 0);
            SendClientMsgBox(user, msg);
            return true;
        }
        packet.set_index(savedIdx);
        return false;
    }

    packet.set_index(savedIdx);
    return false;
}

} // namespace Myth70s2n
