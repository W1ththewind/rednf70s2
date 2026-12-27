int Dispatcher_DungeonNPCBuffInfo::dispatch_sig(CUser* user, PacketBuf& packet)
{
#if !remake_verify
    // MYTH70S2N_PACK4_NPC_BUFF
    if (Myth70s2n::Config::Get().enableNpcFavor)
        return Myth70s2n::HandleDungeonNpcBuffInfo(user, packet);
#endif
    (void)user;
    (void)packet;
    return 0;
}
