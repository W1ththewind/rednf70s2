#ifndef DNF_GAME_MYTH70S2N_PACK4_NPC_FAVOR_H_
#define DNF_GAME_MYTH70S2N_PACK4_NPC_FAVOR_H_

// ============================================================================
// Myth70s2n Pack 4 — Native 70s2n NPC Favorability System (enableNpcFavor).
// Implements taiwan_cain.charac_npc 600B (50 x 12B) persistence, NOTI 0xC2,
// CMD 0xE1 (with inventory-full mail fallback), CMD 0x114 (dungeon NPC buff),
// TimerNPCMoodChange (100s), daily reset/decay/trust mail, and level-up gifts.
// ============================================================================

#include "MythConfig.h"

class CUser;
class PacketBuf;

namespace Myth70s2n
{

// Shared system single-item mail helper (used by Pack 4 NPC gifts & Pack 5 //fd_mail)
void SendSingleItemMail(int characNo, const char* sender, const char* title,
                        unsigned int gold, int itemId, int itemCount);

// TimerNPCMoodChange hooks
void RegisterNpcMoodTimer();
bool HandleNpcMoodTimer();

// CUser NPC favorability hooks
void SendNpcRelationShipFavor(CUser* user);
void ResetNpcRelationShipDailyData(CUser* user);
void ProcessNpcGiftOnLevelUp(CUser* user);

// Packet dispatcher hooks
int HandleGiveGiftToNpc(CUser* user, PacketBuf& packet);
int HandleDungeonNpcBuffInfo(CUser* user, PacketBuf& packet);

} // namespace Myth70s2n

#endif // DNF_GAME_MYTH70S2N_PACK4_NPC_FAVOR_H_
