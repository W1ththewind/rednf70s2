unsigned int CHackLog_OverDamage::GetBossTowerLimitDamage()
{
#if !remake_verify
    // MYTH70S2N_M6_BOSS_TOWER_DAMAGE
    const unsigned int cfgLim =
        static_cast<unsigned int>(Myth70s2n::Config::Get().overDamageLimit);
    if (cfgLim > 0)
        return cfgLim;
#endif
    return _S_KILL_MONSTER_OVER_DAMAGE_CONST[5];
}