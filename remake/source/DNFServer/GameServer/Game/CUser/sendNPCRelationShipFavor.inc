void CUser::sendNPCRelationShipFavor()
{
#if !remake_verify
    // MYTH70S2N_PACK4_SEND_FAVOR
    if (Myth70s2n::Config::Get().enableNpcFavor)
        Myth70s2n::SendNpcRelationShipFavor(this);
#endif
}
