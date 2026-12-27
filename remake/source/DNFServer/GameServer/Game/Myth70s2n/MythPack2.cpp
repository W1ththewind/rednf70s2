#include "MythPack2.h"

#include <cstring>
#include <stdint.h>

#include "../CAvatarItemMgr.h"
#include "../CDataManager.h"
#include "../CEquipItem.h"
#include "../CInventory.h"
#include "../CItem.h"
#include "../CStackableItem.h"
#include "../CUser.h"
#include "../GamePODTypes.h"
#include "../InterfacePacketBuf.h"
#include "../Inven_Item.h"
#include "../PacketBuf.h"
#include "../PacketGuard.h"
#include "../SkillSlot.h"

// External DB task symbol (defined in W8LT_DBTask.cpp, ORIG 0x0843081c)
class DB_UpdateAvatarJewelSlot
{
public:
    static void makeRequest(unsigned int characNo, unsigned int avatarKey,
                            const stAvatarEmblemInfo_t* emblem);
};

namespace Myth70s2n
{

namespace
{

// Exact color mask tables from libmyth.so .rodata (@0x252102 / @0x2520f8):
// preset 1=Red/Red, 2=Yellow/Yellow, 3=Green/Green, 4=Blue/Blue, 5=Platinum/None
static const uint16_t kSocketColor0[5] = { 0x0001, 0x0002, 0x0004, 0x0008, 0x0010 };
static const uint16_t kSocketColor1[5] = { 0x0001, 0x0002, 0x0004, 0x0008, 0x0000 };

inline uint32_t read24LE(const unsigned char* p)
{
    return static_cast<uint32_t>(p[0]) |
           (static_cast<uint32_t>(p[1]) << 8) |
           (static_cast<uint32_t>(p[2]) << 16);
}

inline void write24LE(unsigned char* p, uint32_t v)
{
    p[0] = static_cast<unsigned char>(v & 0xffu);
    p[1] = static_cast<unsigned char>((v >> 8) & 0xffu);
    p[2] = static_cast<unsigned char>((v >> 16) & 0xffu);
}

inline uint16_t getPresetColor0(unsigned char preset)
{
    if (preset >= 1 && preset <= 5)
        return kSocketColor0[preset - 1];
    return 0;
}

inline uint16_t getPresetColor1(unsigned char preset)
{
    if (preset >= 1 && preset <= 5)
        return kSocketColor1[preset - 1];
    return 0;
}

}  // namespace

// ============================================================================
// 1. Retro Skill Window (5 tabs x 38 slots = [8..197], quickslots 0..7 + 0xc6..0xcb)
// ============================================================================

int GetRetroSkillSlotGroup(int slot)
{
    // Exact match of libmyth.so hookSkillSlot__get_skillslot_group (0x0e39b0)
    if (slot < 8 || slot > 0xc5)
        return -1;
    if (slot <= 0x2d) return 0;   // [8 .. 45]
    if (slot <= 0x53) return 1;   // [46 .. 83]
    if (slot <= 0x79) return 2;   // [84 .. 121]
    if (slot <= 0x9f) return 3;   // [122 .. 159]
    return 4;                     // [160 .. 197]
}

static int scanRetroQuickAndGroup(const _Mastered_skill* buf, int skillIdx,
                                  int group, bool scanQuick)
{
    if (scanQuick)
    {
        // Subtle 70s2n rule (0x0e338a / 0x0e3a22):
        // when searching for empty slot (skillIdx == 0), scan 0..5;
        // when searching for a real skill (skillIdx >= 1), scan 0..7 (8 quickslots).
        const int maxQuick = (skillIdx < 1) ? 5 : 7;
        for (int i = 0; i <= maxQuick; ++i)
        {
            if (static_cast<int>(static_cast<unsigned char>(buf[i].m_index)) == skillIdx)
                return i;
        }
        // Extended quickslots 0xc6..0xcb (6 slots)
        for (int i = 0xc6; i <= 0xcb; ++i)
        {
            if (static_cast<int>(static_cast<unsigned char>(buf[i].m_index)) == skillIdx)
                return i;
        }
    }

    const int start = group * 0x26 + 8;
    const int end = start + 0x26;
    if (start < 8 || end > 0xc6)
        return -1;

    for (int i = start; i < end; ++i)
    {
        if (static_cast<int>(static_cast<unsigned char>(buf[i].m_index)) == skillIdx)
            return i;
    }
    return -1;
}

int GetRetroSkillSlotNo(const SkillSlot* self, int skillIdx, int group,
                        int kind, bool checkCombo)
{
    if (!self || self->m_parent == 0)
        return -1;
    const _Mastered_skill* buf =
        self->get_skillslot_buf(static_cast<ENUM_SKILL_TREE_KIND>(kind));
    if (!buf)
        return -1;
    const bool scanQuick = checkCombo && self->checkComboSkillInsertQuickSlot(skillIdx);
    return scanRetroQuickAndGroup(buf, skillIdx, group, scanQuick);
}

int GetRetroSkillSlotNoBuf(const SkillSlot* self, const _Mastered_skill* buf,
                           int skillIdx, int group, bool checkCombo)
{
    if (!self || self->m_parent == 0 || !buf)
        return -1;
    return scanRetroQuickAndGroup(buf, skillIdx, group, checkCombo);
}

// ============================================================================
// 2. Equipment Jewel Sockets (Inven_Item +0x15..+0x1e, 10 bytes)
// ============================================================================

void ResetEquipJewelData(Inven_Item* item)
{
    if (!Config::Get().enableEquipJewel || !item)
        return;
    if (item->isEquipableItemType())
    {
        unsigned char* raw = reinterpret_cast<unsigned char*>(item);
        std::memset(raw + 0x15, 0, 10);
    }
}

void CopyEquipJewelData(Inven_Item* dst, const Inven_Item* src)
{
    if (!Config::Get().enableEquipJewel || !dst || !src)
        return;
    if (dst->isEquipableItemType())
    {
        unsigned char* d = reinterpret_cast<unsigned char*>(dst);
        const unsigned char* s = reinterpret_cast<const unsigned char*>(src);
        std::memcpy(d + 0x15, s + 0x15, 10);
    }
}

void MaybeEmitEquipJewelPrefix(InterfacePacketBuf* buf, const Inven_Item& item)
{
    if (!Config::Get().enableEquipJewel || !buf)
        return;
    if (item.isEmpty() || item.m_itemType != 1)
        return;

    const unsigned char* raw = reinterpret_cast<const unsigned char*>(&item);
    const unsigned char preset = raw[0x15];
    if (preset == 0)
        return;

    // 25-byte wire structure expected by Fd.dll after magic 0xEF + int32(25):
    //   [0..1]   u16 color0    [2..5]   u32 jewel0 (24-bit LE, high byte 0)
    //   [6..7]   u16 color1    [8..11]  u32 jewel1 (24-bit LE, high byte 0)
    //   [12..13] u16 0         [14..17] u32 jewel2 (24-bit LE, high byte 0)
    //   [18..24] 7 zero bytes
    unsigned char payload[25];
    std::memset(payload, 0, sizeof(payload));

    const uint16_t c0 = getPresetColor0(preset);
    const uint16_t c1 = getPresetColor1(preset);
    const uint32_t j0 = read24LE(raw + 0x16);
    const uint32_t j1 = read24LE(raw + 0x19);
    const uint32_t j2 = read24LE(raw + 0x1c);

    std::memcpy(payload + 0,  &c0, 2);
    std::memcpy(payload + 2,  &j0, 4);
    std::memcpy(payload + 6,  &c1, 2);
    std::memcpy(payload + 8,  &j1, 4);
    // payload + 12..13 stays 0
    std::memcpy(payload + 14, &j2, 4);

    buf->put_byte(0xef);
    buf->put_int(0x19);
    buf->put_binary(reinterpret_cast<char*>(payload), 0x19);
}

bool HandleAddSocketToEquip(CUser* user, PacketBuf& packet, int& outResult)
{
    if (!Config::Get().enableEquipJewel || !user)
        return false;

    const int savedIdx = packet.get_index();
    short slotA = -1;
    unsigned long itemId = static_cast<unsigned long>(-1);
    packet.get_short(slotA);
    packet.get_int(itemId);

    if (itemId == static_cast<unsigned long>(-1))
    {
        packet.set_index(savedIdx);
        return false;
    }

    CItem* meta = G_CDataManager()->find_item(static_cast<int>(itemId));
    const int equipType = meta ? static_cast<CEquipItem*>(meta)->GetItemType() : 0;
    if (equipType <= 9)
    {
        // Avatar item -> rewind and let original Dispatcher_AddSocketToAvatar handle it
        packet.set_index(savedIdx);
        return false;
    }

    // Normal equipment (equipType > 9)
    CInventory* inven = user->getCurCharacInvenW();
    const int uSlotA = static_cast<int>(static_cast<unsigned short>(slotA));
    Inven_Item* item = inven ? inven->GetInvenRef(1, uSlotA) : 0;
    if (!item || item->isEmpty() || static_cast<unsigned long>(item->getKey()) != itemId)
    {
        user->SendCmdErrorPacket(static_cast<ENUM_CMDPACKET>(0xd1), 4);
        outResult = 0;
        return true;
    }

    unsigned char* raw = reinterpret_cast<unsigned char*>(item);
    if (raw[0x15] != 0)
    {
        // Already socketed
        user->SendUpdateItemList(CUser::eSendTarget_1,
                                 static_cast<ENUM_ITEMSPACE>(0), uSlotA);
        user->SendCmdErrorPacket(static_cast<ENUM_CMDPACKET>(0xd1), 0x13);
        outResult = 0;
        return true;
    }

    short slotB = -1;
    packet.get_short(slotB);

    // Weapon (10) and Title (11) cannot be socketed
    if (equipType == 0x0a || equipType == 0x0b)
    {
        user->SendCmdErrorPacket(static_cast<ENUM_CMDPACKET>(0xd1), 0x13);
        outResult = 0;
        return true;
    }

    unsigned char preset = 5;  // Sub-equip / Magic Stone -> Platinum (1 socket)
    if (equipType == 0x10 || equipType == 0x13)
        preset = 1;            // Coat / Pants -> Red/Red
    else if (equipType == 0x0d || equipType == 0x11)
        preset = 2;            // Shoulder / Necklace -> Yellow/Yellow
    else if (equipType == 0x0c || equipType == 0x0e)
        preset = 3;            // Waist / Ring -> Green/Green
    else if (equipType == 0x0f || equipType == 0x12)
        preset = 4;            // Shoes / Bracelet -> Blue/Blue

    const int uSlotB = static_cast<int>(static_cast<unsigned short>(slotB));
    if (!inven->delete_item(static_cast<INVEN_TYPE>(1), uSlotB, 1,
                            static_cast<eItemDelReason>(0x1b), true))
    {
        outResult = 0x11;
        return true;
    }

    raw[0x15] = preset;
    user->SendUpdateItemList(CUser::eSendTarget_1,
                             static_cast<ENUM_ITEMSPACE>(0), uSlotA);

    PacketGuard pg;
    pg.put_header(1, 0xd1);
    pg.put_byte(1);
    pg.put_byte(0xff);
    pg.put_short(uSlotA);
    pg.put_short(uSlotB);
    pg.finalize(true);
    user->Send(pg);

    outResult = 0;
    return true;
}

int HandleUseJewel(CUser* user, PacketBuf& packet)
{
    if (!user || user->get_state() != 3)
        return 0;

    short targetSlot = -1;
    unsigned long targetItemId = static_cast<unsigned long>(-1);
    char count = -1;
    packet.get_short(targetSlot);
    packet.get_int(targetItemId);
    packet.get_byte(count);

    if (targetItemId == static_cast<unsigned long>(-1))
    {
        user->SendCmdErrorPacket(static_cast<ENUM_CMDPACKET>(0xcc), 4);
        return 0;
    }

    CInventory* inven = user->getCurCharacInvenW();
    CItem* targetMeta = G_CDataManager()->find_item(static_cast<int>(targetItemId));
    if (!inven || !targetMeta)
    {
        user->SendCmdErrorPacket(static_cast<ENUM_CMDPACKET>(0xcc), 4);
        return 0;
    }

    const int equipType = static_cast<CEquipItem*>(targetMeta)->GetItemType();
    const int invenType = (equipType <= 9) ? 2 : 1;  // 2=AVATAR, 1=EQUIP
    const int uTargetSlot = static_cast<int>(static_cast<unsigned short>(targetSlot));

    Inven_Item* target = inven->GetInvenRef(invenType, uTargetSlot);
    if (!target || target->isEmpty() ||
        static_cast<unsigned long>(target->getKey()) != targetItemId)
    {
        user->SendCmdErrorPacket(static_cast<ENUM_CMDPACKET>(0xcc), 4);
        return 0;
    }

    if (user->CheckItemLock(invenType, uTargetSlot))
    {
        user->SendCmdErrorPacket(static_cast<ENUM_CMDPACKET>(0xcc), 0xd5);
        return 0;
    }

    stAvatarEmblemInfo_t localEmblem;
    std::memset(&localEmblem, 0, sizeof(localEmblem));
    stAvatarEmblemInfo_t* emblemPtr = &localEmblem;

    if (invenType == 2)
    {
        const char* p = inven->GetAvatarItemMgrR()->getJewelSocketData(
            target->get_add_info());
        emblemPtr = const_cast<stAvatarEmblemInfo_t*>(
            reinterpret_cast<const stAvatarEmblemInfo_t*>(p));
    }
    else
    {
        const unsigned char* raw = reinterpret_cast<const unsigned char*>(target);
        const unsigned char preset = raw[0x15];
        localEmblem.stEmblemSocket[0].emblemSocketType_ = getPresetColor0(preset);
        localEmblem.stEmblemSocket[0].emblemItemIdxU_   = read24LE(raw + 0x16);
        localEmblem.stEmblemSocket[1].emblemSocketType_ = getPresetColor1(preset);
        localEmblem.stEmblemSocket[1].emblemItemIdxU_   = read24LE(raw + 0x19);
        localEmblem.stEmblemSocket[2].emblemSocketType_ = 0;
        localEmblem.stEmblemSocket[2].emblemItemIdxU_   = read24LE(raw + 0x1c);
    }

    if (!emblemPtr || static_cast<unsigned char>(count) > 3)
    {
        user->SendCmdErrorPacket(static_cast<ENUM_CMDPACKET>(0xcc), 4);
        return 0;
    }

    const int nCount = static_cast<int>(static_cast<unsigned char>(count));
    for (int i = 0; i < nCount; ++i)
    {
        short jewelSlot = -1;
        unsigned long jewelItemId = static_cast<unsigned long>(-1);
        char sockIdx = -1;
        packet.get_short(jewelSlot);
        packet.get_int(jewelItemId);
        packet.get_byte(sockIdx);

        const int uJewelSlot = static_cast<int>(static_cast<unsigned short>(jewelSlot));
        Inven_Item* jSlot = inven->GetInvenRef(1, uJewelSlot);
        if (!jSlot || jSlot->isEmpty() ||
            static_cast<unsigned long>(jSlot->getKey()) != jewelItemId ||
            static_cast<unsigned char>(sockIdx) > 2)
        {
            user->SendCmdErrorPacket(static_cast<ENUM_CMDPACKET>(0xcc), 0x11);
            return 0;
        }

        CItem* jItem = G_CDataManager()->find_item(static_cast<int>(jewelItemId));
        if (!jItem)
            return 0;
        if (!jItem->is_stackable() ||
            static_cast<CStackableItem*>(jItem)->GetItemType() != 0x14)
        {
            user->SendCmdErrorPacket(static_cast<ENUM_CMDPACKET>(0xcc), 0x11);
            return 0;
        }

        const unsigned short targetMask =
            static_cast<CStackableItem*>(jItem)->getJewelTargetSocket();
        const unsigned char uSock = static_cast<unsigned char>(sockIdx);
        if ((targetMask & emblemPtr->stEmblemSocket[uSock].emblemSocketType_) == 0)
        {
            user->SendCmdErrorPacket(static_cast<ENUM_CMDPACKET>(0xcc), 4);
            return 0;
        }

        inven->delete_item(static_cast<INVEN_TYPE>(1), uJewelSlot, 1,
                           static_cast<eItemDelReason>(8), true);
        emblemPtr->stEmblemSocket[uSock].emblemItemIdxU_ =
            static_cast<unsigned int>(jewelItemId);
    }

    if (invenType == 2)
    {
        DB_UpdateAvatarJewelSlot::makeRequest(
            static_cast<unsigned int>(user->getCurCharacNo()),
            static_cast<unsigned int>(target->m_addInfo2),
            emblemPtr);
        user->SendUpdateItemList(CUser::eSendTarget_1,
                                 static_cast<ENUM_ITEMSPACE>(1), uTargetSlot);
    }
    else
    {
        // Write 3x 24-bit jewel IDs back into +0x16..+0x1e, preserving +0x15 & +0x1f!
        unsigned char* raw = reinterpret_cast<unsigned char*>(target);
        write24LE(raw + 0x16, emblemPtr->stEmblemSocket[0].emblemItemIdxU_);
        write24LE(raw + 0x19, emblemPtr->stEmblemSocket[1].emblemItemIdxU_);
        write24LE(raw + 0x1c, emblemPtr->stEmblemSocket[2].emblemItemIdxU_);
        user->SendUpdateItemList(CUser::eSendTarget_1,
                                 static_cast<ENUM_ITEMSPACE>(0), uTargetSlot);
    }

    PacketGuard pg;
    pg.put_header(1, 0xcc);
    pg.put_int(1);
    pg.finalize(true);
    user->Send(pg);
    return 0;
}

const char* GetZeroAvatarEmblemData()
{
    static stAvatarEmblemInfo_t s_zeroEmblem;
    static bool s_inited = false;
    if (!s_inited)
    {
        std::memset(&s_zeroEmblem, 0, sizeof(s_zeroEmblem));
        s_inited = true;
    }
    return reinterpret_cast<const char*>(&s_zeroEmblem);
}

}  // namespace Myth70s2n
