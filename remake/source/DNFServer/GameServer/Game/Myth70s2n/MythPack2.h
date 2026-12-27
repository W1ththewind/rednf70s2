#ifndef MYTH70S2N_PACK2_H_
#define MYTH70S2N_PACK2_H_

// Pack 2 (M3): Retro Skill Window (5x38 + 0xc4 guild slots),
// Equipment Jewel Sockets (Inven_Item +0x15..+0x1e 10B + 0xEF+25B wire prefix +
// CMD 0xD1 / CMD 0xCC), Hide Avatar Socket, Multi-Mail >10 split, AddAvatarItem d=3.
// All hooks are compiled strictly under `#if !remake_verify`.

#include "MythConfig.h"

class SkillSlot;
struct _Mastered_skill;
class Inven_Item;
class InterfacePacketBuf;
class CUser;
class PacketBuf;

namespace Myth70s2n
{

// ---- 1. Retro Skill Window helpers ----
int GetRetroSkillSlotGroup(int slot);
int GetRetroSkillSlotNo(const SkillSlot* self, int skillIdx, int group,
                        int kind, bool checkCombo);
int GetRetroSkillSlotNoBuf(const SkillSlot* self, const _Mastered_skill* buf,
                           int skillIdx, int group, bool checkCombo);

// ---- 2. Equipment Jewel Socket helpers ----
void ResetEquipJewelData(Inven_Item* item);
void CopyEquipJewelData(Inven_Item* dst, const Inven_Item* src);
void MaybeEmitEquipJewelPrefix(InterfacePacketBuf* buf, const Inven_Item& item);

// Returns true if `packet` was handled as a normal equipment item (equipType > 9);
// returns false (with packet index rewound) to fall through to original avatar path.
bool HandleAddSocketToEquip(CUser* user, PacketBuf& packet, int& outResult);

// Full CMD 0xCC (Dispatcher_UseJewel) handler for both normal equipment and avatars.
int HandleUseJewel(CUser* user, PacketBuf& packet);

// Returns pointer to a static zero-initialized stAvatarEmblemInfo_t when
// equipJewel && hideAvatarSocket are active.
const char* GetZeroAvatarEmblemData();

}  // namespace Myth70s2n

#endif  // MYTH70S2N_PACK2_H_
