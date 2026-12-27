void CUser::processNPCGiftOnLevelUp()
{
#if !remake_verify
    // MYTH70S2N_PACK4_LVLUP_GIFT
    if (Myth70s2n::Config::Get().enableNpcFavor)
        Myth70s2n::ProcessNpcGiftOnLevelUp(this);
#endif
}