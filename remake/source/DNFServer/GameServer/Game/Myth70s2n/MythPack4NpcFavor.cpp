#include "MythPack4NpcFavor.h"

#include "../CDataManager.h"
#include "../CEnvironment.h"
#include "../CInventory.h"
#include "../CItem.h"
#include "../CMailBoxHelper.h"
#include "../CUser.h"
#include "../CUserCharacInfo.h"
#include "../GlobalData.h"
#include "../Inven_Item.h"
#include "../MySQL.h"
#include "../NPCDynamicInfo.h"
#include "../NPCDynamicInfoManager.h"
#include "../NPCScript.h"
#include "../PacketBuf.h"
#include "../PacketGuard.h"
#include "../RDARScriptStringManager.h"
#include "../TimerQueue.h"

#include <pthread.h>
#include <stdio.h>
#include <string.h>
#include <utility>
#include <vector>

namespace Myth70s2n
{

namespace
{

static const int kMaxFavorableNpcs = 50;
static const int kNpcBlobBytes = 50 * 12; // 600 == 0x258

#pragma pack(push, 1)
struct NpcFavorSlot
{
    unsigned short favorExp;        // +0x00
    unsigned short dailyGiftCount;  // +0x02
    unsigned char  trustMailSent;   // +0x04
    unsigned char  lastRewardLevel; // +0x05
    unsigned short noGiftDays;      // +0x06
    int            maxFavorStartTs; // +0x08
};

struct GiveGiftResp44
{
    unsigned char  pad00[4];        // +0x00
    unsigned char  b04;             // +0x04 (0)
    unsigned char  noRewardFlag;    // +0x05 (1 = no reward / failed, 0 = reward given)
    unsigned char  giftResult;      // +0x06 (0 = ok, 2 = daily limit, else result enum)
    unsigned char  favorChange;     // +0x07 (0 = same, 1 = up, 2 = down)
    unsigned char  mood;            // +0x08
    unsigned char  giftType;        // +0x09
    unsigned char  levelChange;     // +0x0a (0 = same, 1 = reached Lv4, 2 = dropped)
    unsigned char  pad0b;           // +0x0b
    int            f0c;             // +0x0c (0)
    int            npcId;           // +0x10
    int            slot;            // +0x14
    int            newFavorExp;     // +0x18
    int            remainItemCount; // +0x1c
    int            rewardItemId;    // +0x20
    int            rewardItemCount; // +0x24
    int            giftItemId;      // +0x28
};
#pragma pack(pop)

// Dedicated main-thread MySQL handle to taiwan_cain (mirrors libmyth.so mysql_cain)
pthread_mutex_t s_cainDbMutex = PTHREAD_MUTEX_INITIALIZER;
struct ScopedCainLock {
    pthread_mutex_t* m;
    explicit ScopedCainLock(pthread_mutex_t* mtx) : m(mtx) { pthread_mutex_lock(m); }
    ~ScopedCainLock() { pthread_mutex_unlock(m); }
};
MySQL* s_mysqlCain = NULL;
bool   s_mysqlCainWarned = false;

MySQL* EnsureCainDb()
{
    if (s_mysqlCain != NULL)
    {
        if (s_mysqlCain->ping() == 0)
            return s_mysqlCain;
        s_mysqlCain->close();
        delete s_mysqlCain;
        s_mysqlCain = NULL;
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
    strncpy(dbName, ci.m_db, sizeof(dbName) - 1); dbName[sizeof(dbName) - 1] = '\0';

    if (!db->open(host, ci.m_port, dbName, user, pass))
    {
        if (!s_mysqlCainWarned)
        {
            fprintf(stderr, "[MythPack4] WARN: failed to open MySQL `%s` on %s:%u\n",
                    dbName, host, ci.m_port);
            s_mysqlCainWarned = true;
        }
        delete db;
        return NULL;
    }

    s_mysqlCain = db;
    return s_mysqlCain;
}

int LoadNpcFavorBlob(int characNo, NpcFavorSlot outSlots[kMaxFavorableNpcs])
{
    ScopedCainLock cainLock(&s_cainDbMutex); // load
    MySQL* db = EnsureCainDb();
    if (db == NULL)
        return 0;

    db->set_query("select npc_data from charac_npc where charac_no=%d", characNo);
    if (!db->exec(true))
        return 0;
    if (db->get_n_rows() != 1 || !db->fetch())
        return 0;

    if (!db->get_binary(0, reinterpret_cast<unsigned char*>(outSlots), kNpcBlobBytes))
        return 0;
    const int binLen = db->get_binary_length(0);
    return (binLen > kNpcBlobBytes) ? kNpcBlobBytes : binLen;
}

bool SaveNpcFavorBlob(int characNo, const NpcFavorSlot slots[kMaxFavorableNpcs])
{
    ScopedCainLock cainLock(&s_cainDbMutex); // save
    MySQL* db = EnsureCainDb();
    if (db == NULL)
        return false;

    char* escaped = db->blob_to_str(
        0, const_cast<NpcFavorSlot*>(slots), kNpcBlobBytes);
    if (escaped == NULL)
        return false;

    db->set_query("upDate charac_npc set npc_data='%s' where charac_no=%d",
                  escaped, characNo);
    if (!db->exec(true))
        return false;

    if (db->getAffectedRowCount() == 0)
    {
        db->set_query(
            "insert ignore into charac_npc (charac_no, npc_cnt, npc_data) values (%d, 0, '')",
            characNo);
        db->exec(true);
        db->set_query("upDate charac_npc set npc_data='%s' where charac_no=%d",
                      escaped, characNo);
        if (!db->exec(true))
            return false;
    }
    return true;
}

int FindFavorableNpcSlotIndex(const CNPCScriptList* scriptList, int npcId)
{
    if (scriptList == NULL)
        return -1;
    const std::vector<int>& favList = scriptList->m_npcCommon.m_favorableNpcList;
    for (int i = 0; i < static_cast<int>(favList.size()) && i < kMaxFavorableNpcs; ++i)
    {
        if (favList[i] == npcId)
            return i;
    }
    return -1;
}

int GetFavorableNpcIdBySlot(const CNPCScriptList* scriptList, int idx)
{
    if (scriptList == NULL || idx < 0)
        return -1;
    const std::vector<int>& favList = scriptList->m_npcCommon.m_favorableNpcList;
    if (idx >= static_cast<int>(favList.size()))
        return -1;
    return favList[idx];
}

int ApplyNoGiftDecay(const CNPCScript* script, int noGiftDays, int curFavor)
{
    if (script == NULL)
        return curFavor;
    const stFavorableRelationShip_t& fav = script->getNpcScript().m_favorableRelationShip;
    if (static_cast<int>(fav.m_dialogDayGap1) < noGiftDays)
    {
        const int decay = static_cast<int>(fav.m_dialogDayGap2);
        const int baseFavor = fav.m_defaultFavor;
        if (curFavor >= baseFavor + decay)
            return curFavor - decay;
        return baseFavor;
    }
    return curFavor;
}

} // anonymous namespace

// ============================================================================
// Shared Single-Item System Mail Helper (mirrors libmyth sendItemMaillSigle)
// ============================================================================
void SendSingleItemMail(int characNo, const char* sender, const char* title,
                        unsigned int gold, int itemId, int itemCount)
{
    if (sender == NULL) sender = "";
    if (title == NULL) title = "";

    std::vector<std::pair<int, int> > items;
    items.push_back(std::make_pair(itemId, itemCount));

    Inven_Item postalItem;
    WongWork::CMailBoxHelper::MakeSystemMultiMailPostal(items, &postalItem, 1);

    WongWork::CMailBoxHelper::ReqDBSendNewSystemMultiMail(
        sender, &postalItem, 1, gold,
        static_cast<unsigned int>(characNo),
        title, static_cast<int>(strlen(title)),
        0, static_cast<ENUM_SERVER_GROUP>(0x63), true);
}

// ============================================================================
// 1. TimerNPCMoodChange (100s periodic NPC mood rotation)
// ============================================================================
void RegisterNpcMoodTimer()
{
    TimerQueue* tq = G_TimerQueue();
    if (tq != NULL)
    {
        tq->InsertTimer(
            static_cast<TimerEntry::OBJ_TYPE>(2), 0,
            static_cast<TIMER_MESSAGE>(0x74), 100, 0, 0);
    }
}

bool HandleNpcMoodTimer()
{
    CDataManager* dm = G_CDataManager();
    if (dm != NULL && dm->m_npcDynamicInfo != NULL)
    {
        dm->m_npcDynamicInfo->onTimer();
    }
    RegisterNpcMoodTimer();
    return true;
}

// ============================================================================
// 2. CUser::sendNPCRelationShipFavor (NOTI 0xC2 on character select)
// ============================================================================
void SendNpcRelationShipFavor(CUser* user)
{
    if (user == NULL)
        return;

    CDataManager* dm = G_CDataManager();
    if (dm == NULL || dm->m_npcScriptList == NULL || dm->m_npcDynamicInfo == NULL)
        return;

    NpcFavorSlot slots[kMaxFavorableNpcs];
    memset(slots, 0, sizeof(slots));

    const int characNo = user->getCurCharacNo();
    bool needInitSave = (LoadNpcFavorBlob(characNo, slots) != kNpcBlobBytes);

    unsigned char wireBuf[kMaxFavorableNpcs * 5];
    int wireLen = 0;

    const std::vector<int>& favList = dm->m_npcScriptList->m_npcCommon.m_favorableNpcList;
    const int count = static_cast<int>(favList.size());
    for (int i = 0; i < count && i < kMaxFavorableNpcs; ++i)
    {
        const int npcId = favList[i];
        if (npcId == -1)
            break;

        CNPCDynamicInfo* dyn = dm->m_npcDynamicInfo->getNPCInfo(static_cast<unsigned int>(npcId));
        if (dyn != NULL && dyn->getScript() != NULL)
        {
            const unsigned char mood = static_cast<unsigned char>(dyn->getMood());
            if (slots[i].favorExp == 0)
            {
                slots[i].favorExp = static_cast<unsigned short>(
                    dyn->getScript()->getNpcScript().m_favorableRelationShip.m_defaultFavor);
            }
            unsigned short id16 = static_cast<unsigned short>(npcId);
            unsigned short exp16 = slots[i].favorExp;
            memcpy(wireBuf + wireLen, &id16, 2);
            memcpy(wireBuf + wireLen + 2, &exp16, 2);
            wireBuf[wireLen + 4] = mood;
            wireLen += 5;
        }
    }

    if (needInitSave)
    {
        SaveNpcFavorBlob(characNo, slots);
    }

    PacketGuard pkt;
    pkt.put_header(0, 0xc2);
    pkt.put_int(wireLen);
    pkt.put_binary(reinterpret_cast<char*>(wireBuf), wireLen);
    pkt.finalize(true);
    user->Send(pkt);
}

// ============================================================================
// 3. CUser::resetNPCRelationShipDailyData (daily decay + trust duration mail)
// ============================================================================
void ResetNpcRelationShipDailyData(CUser* user)
{
    if (user == NULL || user->getCurCharacR() == NULL)
        return;

    CDataManager* dm = G_CDataManager();
    if (dm == NULL || dm->m_npcScriptList == NULL || dm->m_npcDynamicInfo == NULL)
        return;

    NpcFavorSlot slots[kMaxFavorableNpcs];
    memset(slots, 0, sizeof(slots));
    const int characNo = user->getCurCharacNo();
    if (LoadNpcFavorBlob(characNo, slots) != kNpcBlobBytes)
        return;

    CNPCScriptList* scriptList = dm->m_npcScriptList;
    CNPCDynamicInfoManager* dynMgr = dm->m_npcDynamicInfo;
    const unsigned short maxTrustNpcs = scriptList->m_npcCommon.m_maxFavorLevelNpc;
    unsigned short curTrustCount = 0;

    for (int i = 0; i < kMaxFavorableNpcs; ++i)
    {
        int favor = static_cast<int>(slots[i].favorExp);
        if (favor == 0)
            continue;

        const int npcId = GetFavorableNpcIdBySlot(scriptList, i);
        if (npcId == -1)
            continue;

        CNPCDynamicInfo* dyn = dynMgr->getNPCInfo(static_cast<unsigned int>(npcId));
        if (dyn == NULL || dyn->getScript() == NULL)
            continue;
        const CNPCScript* script = dyn->getScript();

        unsigned short noGiftDays = slots[i].noGiftDays;
        int maxFavorStartTs = slots[i].maxFavorStartTs;

        if (slots[i].dailyGiftCount == 0)
        {
            ++noGiftDays;
            favor = ApplyNoGiftDecay(script, static_cast<int>(noGiftDays), favor);
        }
        else
        {
            noGiftDays = 0;
        }

        if (maxFavorStartTs > 0 &&
            scriptList->getFavorLevel(static_cast<unsigned short>(favor)) != 4)
        {
            maxFavorStartTs = 0;
        }
        const bool isMaxFavorNow = (maxFavorStartTs != 0);

        if (scriptList->getFavorLevel(static_cast<unsigned short>(favor)) == 4)
        {
            ++curTrustCount;
            if (curTrustCount > maxTrustNpcs)
            {
                favor = static_cast<int>(scriptList->getFavorLevelValue(3)) - 1;
            }
        }

        unsigned char trustSent = slots[i].trustMailSent;
        if (isMaxFavorNow && trustSent == 0)
        {
            const stFavorableRelationShip_t::stPeriodRewardInfo& dur =
                script->getNpcScript().m_favorableRelationShip.m_durationReward;
            const unsigned int nowSec = GlobalData::s_systemTime_.getCurSec();
            const unsigned int elapsedDays =
                (nowSec >= static_cast<unsigned int>(maxFavorStartTs))
                    ? ((nowSec - static_cast<unsigned int>(maxFavorStartTs)) / 86400u)
                    : 0u;
            if (elapsedDays >= static_cast<unsigned int>(dur.m_type))
            {
                const char* senderStr = g_scriptStringManager_.findString(
                    4, dur.m_desc.c_str(), NULL);
                const char* titleStr = g_scriptStringManager_.findString(
                    4, dur.m_param.c_str(), NULL);
                SendSingleItemMail(characNo, senderStr, titleStr, 0, dur.m_a, dur.m_b);
                trustSent = 1;
            }
        }

        slots[i].favorExp = static_cast<unsigned short>(favor);
        slots[i].dailyGiftCount = 0;
        slots[i].trustMailSent = trustSent;
        slots[i].noGiftDays = noGiftDays;
        slots[i].maxFavorStartTs = maxFavorStartTs;
    }

    SaveNpcFavorBlob(characNo, slots);
}

// ============================================================================
// 4. CUser::processNPCGiftOnLevelUp (level-up congratulation mail)
// ============================================================================
void ProcessNpcGiftOnLevelUp(CUser* user)
{
    if (user == NULL)
        return;

    CDataManager* dm = G_CDataManager();
    if (dm == NULL || dm->m_npcScriptList == NULL || dm->m_npcDynamicInfo == NULL)
        return;

    NpcFavorSlot slots[kMaxFavorableNpcs];
    memset(slots, 0, sizeof(slots));
    const int characNo = user->getCurCharacNo();
    if (LoadNpcFavorBlob(characNo, slots) != kNpcBlobBytes)
        return;

    CNPCScriptList* scriptList = dm->m_npcScriptList;
    CNPCDynamicInfoManager* dynMgr = dm->m_npcDynamicInfo;
    const std::vector<int>& rewardNpcs = scriptList->m_npcCommon.m_favorLevelRewardNpcList;
    bool modified = false;

    for (size_t r = 0; r < rewardNpcs.size(); ++r)
    {
        const int npcId = rewardNpcs[r];
        const int idx = FindFavorableNpcSlotIndex(scriptList, npcId);
        if (idx < 0 || idx >= kMaxFavorableNpcs)
            continue;

        int favor = static_cast<int>(slots[idx].favorExp);
        if (favor == 0)
            continue;

        CNPCDynamicInfo* dyn = dynMgr->getNPCInfo(static_cast<unsigned int>(npcId));
        if (dyn == NULL || dyn->getScript() == NULL)
            continue;
        const CNPCScript* script = dyn->getScript();

        favor = ApplyNoGiftDecay(script, static_cast<int>(slots[idx].noGiftDays), favor);

        int maxFavorTs = slots[idx].maxFavorStartTs;
        const bool isTrustLevel =
            (maxFavorTs > 0 && scriptList->getFavorLevel(static_cast<unsigned short>(favor)) == 4);

        if (!isTrustLevel)
        {
            if (maxFavorTs > 0)
                maxFavorTs = 0;
            slots[idx].favorExp = static_cast<unsigned short>(favor);
            slots[idx].maxFavorStartTs = maxFavorTs;
            modified = true;
            continue;
        }

        const unsigned char prevRewardLvl = slots[idx].lastRewardLevel;
        const unsigned short curLvl = static_cast<unsigned short>(user->get_charac_level());
        stFavorableRelationShip_t::stLevelRewardInfo lvlReward =
            script->getLevelRewardInfo(curLvl);
        if (lvlReward.m_level != 0 && lvlReward.m_level != static_cast<unsigned short>(prevRewardLvl))
        {
            const char* senderStr = g_scriptStringManager_.findString(
                4, lvlReward.m_name.c_str(), NULL);
            const char* titleStr = g_scriptStringManager_.findString(
                4, lvlReward.m_desc.c_str(), NULL);
            SendSingleItemMail(
                characNo, senderStr, titleStr, 0,
                static_cast<int>(lvlReward.m_flag0),
                static_cast<int>(lvlReward.m_flag1));
            slots[idx].favorExp = static_cast<unsigned short>(favor);
            slots[idx].lastRewardLevel = static_cast<unsigned char>(lvlReward.m_level);
            modified = true;
        }
    }

    if (modified)
    {
        SaveNpcFavorBlob(characNo, slots);
    }
}

// ============================================================================
// 5. Dispatcher_GiveGiftToNPC::dispatch_sig (CMD 0xE1)
// ============================================================================
int HandleGiveGiftToNpc(CUser* user, PacketBuf& packet)
{
    if (user == NULL)
        return 0;

    short npcId = 0;
    char  giftType = 0;
    short invenSlot = 0;
    unsigned long itemId = 0;
    unsigned long itemCount = 0;

    packet.get_short(npcId);
    packet.get_byte(giftType);
    packet.get_short(invenSlot);
    packet.get_int(itemId);
    packet.get_int(itemCount);

    if (giftType != 0)
    {
        user->SendCmdErrorPacket(static_cast<ENUM_CMDPACKET>(0xe1), 0x13);
        return 0;
    }

    CDataManager* dm = G_CDataManager();
    CInventory* invenW = user->getCurCharacInvenW();
    if (dm == NULL || invenW == NULL || dm->m_npcScriptList == NULL || dm->m_npcDynamicInfo == NULL)
        return 0;

    const Inven_Item* slotPtr = invenW->GetInvenRef(1, static_cast<unsigned short>(invenSlot));
    if (slotPtr == NULL || slotPtr->isEmpty())
    {
        user->SendCmdErrorPacket(static_cast<ENUM_CMDPACKET>(0xe1), 0x11);
        return 0;
    }
    const Inven_Item& slotRef = *slotPtr;
    if (static_cast<unsigned long>(slotRef.getKey()) != itemId)
    {
        user->SendCmdErrorPacket(static_cast<ENUM_CMDPACKET>(0xe1), 0x11);
        return 0;
    }

    CItem* pItem = dm->find_item(static_cast<int>(itemId));
    if (pItem == NULL || pItem->IsImpossibleGift())
    {
        user->SendCmdErrorPacket(static_cast<ENUM_CMDPACKET>(0xe1), 0x13);
        return 0;
    }

    unsigned int curStack = slotRef.isEquipableItemType() ? 1u : static_cast<unsigned int>(slotRef.m_addInfo2);
    if (!slotRef.isEquipableItemType() && curStack < itemCount)
    {
        user->SendCmdErrorPacket(static_cast<ENUM_CMDPACKET>(0xe1), 0x16);
        return 0;
    }

    CNPCDynamicInfo* dyn = dm->m_npcDynamicInfo->getNPCInfo(static_cast<unsigned short>(npcId));
    if (dyn == NULL || dyn->getScript() == NULL || !dyn->getScript()->isFavorableNPC())
    {
        user->SendCmdErrorPacket(static_cast<ENUM_CMDPACKET>(0x114), 7);
        return 0;
    }
    const CNPCScript* script = dyn->getScript();

    const int slotIdx = FindFavorableNpcSlotIndex(dm->m_npcScriptList, static_cast<unsigned short>(npcId));
    if (slotIdx < 0 || slotIdx >= kMaxFavorableNpcs)
        return 0;

    NpcFavorSlot slots[kMaxFavorableNpcs];
    memset(slots, 0, sizeof(slots));
    const int characNo = user->getCurCharacNo();
    if (LoadNpcFavorBlob(characNo, slots) != kNpcBlobBytes)
    {
        memset(slots, 0, sizeof(slots));
        slots[slotIdx].favorExp = static_cast<unsigned short>(
            script->getNpcScript().m_favorableRelationShip.m_defaultFavor);
    }

    GiveGiftResp44 resp;
    memset(&resp, 0, sizeof(resp));
    const ENUM_NPC_MOOD mood = dyn->getMood();
    resp.mood = static_cast<unsigned char>(mood);
    resp.npcId = static_cast<unsigned short>(npcId);
    resp.slot = static_cast<unsigned short>(invenSlot);
    resp.giftType = static_cast<unsigned char>(giftType);
    resp.giftItemId = static_cast<int>(itemId);
    resp.remainItemCount = static_cast<int>(curStack - itemCount);

    unsigned short curFavor = slots[slotIdx].favorExp;
    if (curFavor == 0)
    {
        curFavor = static_cast<unsigned short>(
            script->getNpcScript().m_favorableRelationShip.m_defaultFavor);
        slots[slotIdx].favorExp = curFavor;
    }

    // MYTH70S2N_M6_DAILY_GIFT_FIX: allow full maxDaily gifts/day and
    // do not increment dailyGiftCount on rejection or delete_item failure.
    const unsigned short curDailyCount = slots[slotIdx].dailyGiftCount;
    const unsigned short maxDaily = script->getNpcScript().m_favorableRelationShip.m_maxGiftPerDay;
    unsigned short updatedDailyCount = curDailyCount;

    if (curDailyCount >= maxDaily)
    {
        resp.noRewardFlag = 1;
        resp.levelChange = 0;
        resp.favorChange = 0;
        resp.giftResult = 2;
        resp.newFavorExp = curFavor;
    }
    else
    {
        if (!invenW->delete_item(static_cast<INVEN_TYPE>(1),
                                 static_cast<unsigned short>(invenSlot),
                                 static_cast<int>(itemCount),
                                 static_cast<eItemDelReason>(0xa), true))
        {
            user->SendCmdErrorPacket(static_cast<ENUM_CMDPACKET>(0x114), 1);
            return 0;
        }
        updatedDailyCount = static_cast<unsigned short>(curDailyCount + 1);

        CNPCScriptList* scriptList = dm->m_npcScriptList;
        const int oldLevel = scriptList->getFavorLevel(curFavor);
        ENUM_NPC_FAVOR_GIFT_RESULT_CONST giftRes = static_cast<ENUM_NPC_FAVOR_GIFT_RESULT_CONST>(0);
        const unsigned short rawGain = script->giveGiftItem(
            static_cast<unsigned int>(oldLevel), pItem,
            static_cast<unsigned int>(itemCount), giftRes);

        int changeEnum = 0;
        unsigned char favorChangeByte = 0;

        if (rawGain != 0)
        {
            const int maxFavor = scriptList->getMaxFavorValue();
            const float rate = script->getFavorRatePerMood(mood);
            const short delta = static_cast<short>(static_cast<int>(
                static_cast<float>(static_cast<short>(rawGain)) * rate));

            if (delta < 0)
            {
                if (static_cast<int>(curFavor) > -static_cast<int>(delta))
                    curFavor = static_cast<unsigned short>(static_cast<int>(curFavor) + delta);
                else
                    curFavor = 1;
            }
            else
            {
                int sum = static_cast<int>(curFavor) + delta;
                if (sum > maxFavor)
                    sum = maxFavor;
                curFavor = static_cast<unsigned short>(sum);
            }

            if (delta > 0)
            {
                changeEnum = 1;
                favorChangeByte = 1;
            }
            else if (delta < 0)
            {
                changeEnum = 2;
                favorChangeByte = 2;
            }
        }

        if (static_cast<int>(giftRes) != 0)
        {
            resp.giftResult = static_cast<unsigned char>(giftRes);
            resp.noRewardFlag = 1;
            resp.levelChange = 0;
            resp.favorChange = 0;
            resp.newFavorExp = curFavor;
        }
        else
        {
            int newLevel = scriptList->getFavorLevel(curFavor);
            unsigned char levelChange = 0;

            if (newLevel > oldLevel)
            {
                if (newLevel == 4)
                {
                    const unsigned short maxTrust = scriptList->m_npcCommon.m_maxFavorLevelNpc;
                    unsigned short existingTrust = 0;
                    for (int k = 0; k < kMaxFavorableNpcs; ++k)
                    {
                        if (slots[k].favorExp != 0 &&
                            scriptList->getFavorLevel(slots[k].favorExp) == 4)
                        {
                            ++existingTrust;
                        }
                    }
                    if (existingTrust < maxTrust)
                    {
                        slots[slotIdx].maxFavorStartTs =
                            static_cast<int>(GlobalData::s_systemTime_.getCurSec());
                        levelChange = 1;
                    }
                    else
                    {
                        curFavor = static_cast<unsigned short>(
                            scriptList->getFavorLevelValue(3) - 1);
                        newLevel = 3;
                        levelChange = 0;
                    }
                }
            }
            else if (newLevel < oldLevel)
            {
                levelChange = 2;
                if (oldLevel == 4)
                {
                    slots[slotIdx].maxFavorStartTs = 0;
                }
            }

            Inven_Item reward = script->getGiftRewardItem(
                mood, static_cast<ENUM_NPC_FAVOR_CHANGE_CONST>(changeEnum),
                static_cast<unsigned int>(newLevel));

            resp.giftResult = 0;
            resp.levelChange = levelChange;
            resp.favorChange = favorChangeByte;
            resp.newFavorExp = curFavor;
            resp.noRewardFlag = reward.isEmpty() ? 1 : 0;

            if (!reward.isEmpty())
            {
                const int rwId = reward.getKey();
                const int rwCnt = static_cast<int>(reward.m_addInfo2);
                ENUM_ITEMSPACE outSpace = static_cast<ENUM_ITEMSPACE>(0);
                int addedSlot = user->AddItem(
                    rwId, rwCnt, static_cast<eItemAddReason>(6), outSpace, 0);
                if (addedSlot >= 0)
                {
                    user->SendUpdateItemList(
                        static_cast<CUser::eSendTarget>(1), outSpace, addedSlot);
                }
                else
                {
                    // Inventory full -> mail fallback (UTF-8 matching libmyth)
                    SendSingleItemMail(
                        characNo,
                        "\xe5\x9b\x9e\xe8\xb5\xa0\xe7\xa4\xbc\xe7\x89\xa9",
                        "Npc\xe5\x9b\x9e\xe8\xb5\xa0\xe7\xa4\xbc\xe7\x89\xa9\xe6\x97\xb6\xef\xbc\x8c"
                        "\xe8\x83\x8c\xe5\x8c\x85\xe7\xa9\xba\xe9\x97\xb4\xe4\xb8\x8d\xe8\xb6\xb3\xef\xbc\x8c"
                        "\xe4\xbd\xbf\xe7\x94\xa8\xe9\x82\xae\xe7\xae\xb1\xe5\x8f\x91\xe9\x80\x81\xef\xbc\x81",
                        0, rwId, rwCnt);
                }
                resp.rewardItemId = rwId;
                resp.rewardItemCount = rwCnt;
            }
        }
    }

    PacketGuard pkt;
    pkt.put_header(1, 0xe1);
    pkt.put_byte(1);
    pkt.put_int(static_cast<int>(sizeof(resp)));
    pkt.put_binary(reinterpret_cast<char*>(&resp), static_cast<int>(sizeof(resp)));
    pkt.finalize(true);
    user->Send(pkt);

    slots[slotIdx].favorExp = curFavor;
    slots[slotIdx].dailyGiftCount = updatedDailyCount;
    SaveNpcFavorBlob(characNo, slots);
    return 0;
}

// ============================================================================
// 6. Dispatcher_DungeonNPCBuffInfo::dispatch_sig (CMD 0x114)
// ============================================================================
int HandleDungeonNpcBuffInfo(CUser* user, PacketBuf& /*packet*/)
{
    if (user == NULL)
        return 0;

    CDataManager* dm = G_CDataManager();
    if (dm == NULL || dm->m_npcScriptList == NULL || dm->m_npcDynamicInfo == NULL)
        return 0;

    NpcFavorSlot slots[kMaxFavorableNpcs];
    memset(slots, 0, sizeof(slots));
    if (LoadNpcFavorBlob(user->getCurCharacNo(), slots) != kNpcBlobBytes)
        return 0;

    CNPCScriptList* scriptList = dm->m_npcScriptList;
    CNPCDynamicInfoManager* dynMgr = dm->m_npcDynamicInfo;
    const unsigned int nowSec = GlobalData::s_systemTime_.getCurSec();

    for (int i = 0; i < kMaxFavorableNpcs; ++i)
    {
        const unsigned short favor = slots[i].favorExp;
        const int maxTs = slots[i].maxFavorStartTs;
        if (favor == 0 || maxTs == 0)
            continue;
        if (maxTs > 0 && scriptList->getFavorLevel(favor) != 4)
            continue;

        const int npcId = GetFavorableNpcIdBySlot(scriptList, i);
        if (npcId == -1)
            continue;

        CNPCDynamicInfo* dyn = dynMgr->getNPCInfo(static_cast<unsigned int>(npcId));
        if (dyn == NULL || dyn->getScript() == NULL)
            continue;

        const int days = (nowSec >= static_cast<unsigned int>(maxTs))
                             ? static_cast<int>((nowSec - static_cast<unsigned int>(maxTs)) / 86400u)
                             : 0;
        stFavorableRelationShip_t::stBuffRewardInfo buff =
            dyn->getScript()->getBuffRewardInfo(days);
        if (buff.m_b != 0)
        {
            PacketGuard pkt;
            pkt.put_header(1, 0x114);
            pkt.put_byte(1);
            pkt.put_short(npcId);
            pkt.put_byte(static_cast<unsigned char>(buff.m_b));
            pkt.finalize(true);
            user->Send(pkt);
            break;
        }
    }
    return 0;
}

} // namespace Myth70s2n
