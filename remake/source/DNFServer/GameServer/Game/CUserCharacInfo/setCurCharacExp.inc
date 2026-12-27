void CUserCharacInfo::setCurCharacExp(int exp)
{
#if !remake_verify
    // MYTH70S2N_PACK3_SET_CUR_EXP
    if (m_selected && Myth70s2n::Config::Get().enableCharacBaseStat)
    {
        Myth70s2n::OnSetCurCharacExpBefore(this, exp);
    }
#endif
    enableSaveCharacStat();
    if (m_selected)
    {
    m_selected->m_exp = exp;
    }
}