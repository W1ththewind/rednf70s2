void CUser::resetNPCRelationShipDailyData()
{
#if !remake_verify
    // MYTH70S2N_PACK4_RESET_DAILY
    if (Myth70s2n::Config::Get().enableNpcFavor)
        Myth70s2n::ResetNpcRelationShipDailyData(this);
#endif
}
