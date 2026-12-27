#ifndef DNF_GAME_MYTH70S2N_PACK3_H_
#define DNF_GAME_MYTH70S2N_PACK3_H_

// ============================================================================
// Myth70s2n Pack 3 — Native 70s2n Parity (Heroic Diff 4, Champion/Otherverse,
// Base Stats + fd.charac_ex 48B BLOB + Incremental Exp-to-SP + Quest Clear
// Filter + Unconditional Dungeon Fixes).
// Guarded by #if !remake_verify so upstream remake_verify stays 100% intact.
// ============================================================================

#include "MythConfig.h"

class CUser;
class CUserCharacInfo;
class CParty;
class MSG_SELECT_DUNGEON;

namespace Myth70s2n
{

// ---- Heroic Difficulty (enableHeroDifficulty) ----
void HandleDungeonPermissionHeroic(CParty* party, int rankPoint);

// ---- Champion / Otherverse Mode (enableChampionMode) ----
void OnSelectDungeonBefore(CUser* user, MSG_SELECT_DUNGEON& req);

// ---- SP Table & Exp-to-SP (enableCharacBaseStat) ----
void RecordSpTableEntry(int value);
int  GetCurExpSp(CUser* user);
void OnCheckLevelUpBefore(CUser* user, int expAdd);
void OnSetCurCharacExpBefore(CUserCharacInfo* info, int newExp);

// ---- fd.charac_ex 48B BLOB & Base Stats (enableCharacBaseStat) ----
int  GetCharacExData(int characNo, unsigned char* outBuf, int bufLen);
bool SaveCharacExData(int characNo, const unsigned char* data, int len);
void OnIncreaseStatusAfter(CUser* user, unsigned int itemIdx);
void OnAdjustCharacStatAfter(CUser* user);
void ResetSkillPoint(CUser* user, int kind);
void ResetSFPoint(CUser* user, int kind);
void CharacExReset(CUser* user, bool force);
void OnSelectCharacterAfter(CUser* user);

} // namespace Myth70s2n

#endif // DNF_GAME_MYTH70S2N_PACK3_H_
