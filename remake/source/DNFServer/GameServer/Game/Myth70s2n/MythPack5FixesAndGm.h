#ifndef DNF_GAME_MYTH70S2N_PACK5_FIXES_AND_GM_H_
#define DNF_GAME_MYTH70S2N_PACK5_FIXES_AND_GM_H_

// ============================================================================
// Myth70s2n Pack 5 — Remaining Switches, Unconditional Fixes, & 5 //fd_* GM
// Commands:
//   - Siege Revenge Condition (5..9->1, 10..14->2, >=15->3)
//   - PowerWar Statue Ranker DB Load/Save (d_guild.power_war_statue_ranker)
//   - StepUp Proper Dungeon Clear Reward (2/4/6/8/10 -> 0x29f333 max 5)
//   - VendingMachine Premium Check (machine=1,type=1 -> NOTI 0xE9 msgbox)
//   - 5 //fd_* GM Commands (//fd_tod, //fd_ranker, //fd_ext, //fd_q, //fd_mail)
// ============================================================================

#include "MythConfig.h"

class CUser;
class PacketBuf;
class Stream;

namespace Myth70s2n
{

// Unconditional fix: Siege Revenge Dungeon Enter Condition
void FixRevengeDungeonEnterCondition(CUser* user, unsigned char attackCount);

// Unconditional fix: PowerWar Statue Ranker DB loader
bool HandleLoadPowerWarStatueRanker(int userIdx, int slot, Stream* stream);

// Unconditional fix: StepUp clear count reward (2/4/6/8/10 -> item 0x29f333)
void OnProcessCheckStepUpAfter(CUser* user);

// Unconditional fix: VendingMachine black diamond (premium 0xc) check
// Returns true if blocked (caller should return 0 immediately).
bool CheckVendingMachinePremiumBlock(CUser* user, PacketBuf& packet);

// 5 //fd_* GM commands. Returns true if handled (caller should return 0).
bool TryHandleMythGmCommand(CUser* user, PacketBuf& packet);

} // namespace Myth70s2n

#endif // DNF_GAME_MYTH70S2N_PACK5_FIXES_AND_GM_H_
