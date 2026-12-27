void InterfacePacketBuf::put_packet(const Inven_Item& item)
{
#if !remake_verify
    Myth70s2n::MaybeEmitEquipJewelPrefix(this, item);
#endif
    m_packetBuf->put_packet(item);
}