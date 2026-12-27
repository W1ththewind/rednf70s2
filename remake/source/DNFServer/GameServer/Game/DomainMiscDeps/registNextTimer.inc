// ORIG 0x086381ec：真实空操作定时注册函数（仅 ret）。
void TimerNPCMoodChange::registNextTimer(long /*sec*/)
{
#if !remake_verify
    // MYTH70S2N_PACK4_MOOD_REG
    if (Myth70s2n::Config::Get().enableNpcFavor)
        Myth70s2n::RegisterNpcMoodTimer();
#endif
}