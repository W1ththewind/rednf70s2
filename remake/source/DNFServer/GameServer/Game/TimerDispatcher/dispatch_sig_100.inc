bool TimerNPCMoodChange::dispatch_sig(int p1, int p2, memberIdentificationNumber_t p3)
{
    // ORIG 0x86381e2：空函数（纯 ret），恒返 1
#if !remake_verify
    // MYTH70S2N_PACK4_MOOD_TICK
    if (Myth70s2n::Config::Get().enableNpcFavor)
        return Myth70s2n::HandleNpcMoodTimer();
#endif
    return 1;
}