bool SkillSlot::checkMoveComboSkillSlot(unsigned char slot1, unsigned char slot2)
{
    if (m_parent == 0)
    {
        return false;
    }
#if !remake_verify
    const unsigned char quickLim = Myth70s2n::Config::Get().enableRetroSkillWindow ? 9 : 6;
    if (((CUserCharacInfo*)m_parent)->get_charac_job() == 9 &&
        (slot1 < quickLim || slot2 < quickLim))
#else
    if (((CUserCharacInfo*)m_parent)->get_charac_job() == 9 &&
        (slot1 < 6 || slot2 < 6))
#endif
    {
        return false;
    }
    return true;
}