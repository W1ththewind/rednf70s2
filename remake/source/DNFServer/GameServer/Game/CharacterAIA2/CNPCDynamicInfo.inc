CNPCDynamicInfo::CNPCDynamicInfo(const CNPCScript* script) throw()
    : m_script(script), m_moodState(3), m_field8(0x7fffffff), m_fieldc(0)
{
#if !remake_verify
    // MYTH70S2N_PACK4_MOOD_INIT
    if (Myth70s2n::Config::Get().enableNpcFavor)
        m_moodState = static_cast<ENUM_NPC_MOOD>(2);
#endif
}