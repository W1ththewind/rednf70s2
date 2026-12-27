const char* CAvatarItemMgr::getJewelSocketData(int key) const
{
#if !remake_verify
    if (Myth70s2n::Config::Get().enableEquipJewel && Myth70s2n::Config::Get().suppressAvatarJewelSocket)
        return Myth70s2n::GetZeroAvatarEmblemData();
#endif
    Avatar_Item* item = _FindItemAll(key);
    if (item == 0)
        return (const char*)&m_emblemInfo;
    return item->getJewelSocketData();
}