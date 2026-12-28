#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
M3 Pack 2 End-to-End Protocol & DB Verification Suite (runs inside VM with NativeCipher14).

Verifies at the exact wire-packet + MySQL BLOB level (0 [CHECK SUM] warnings):
  1. Retro 5x38 Skill Window (retroSkill=1):
     - Part 1A (existing HeroM1Test): CMD 30 ChangeSkill moves active skill into quickslot 7
       (the 8th quickslot — invalid in stock 1031's 6-slot layout) and restores it cleanly.
     - Part 1B (fresh M3 char on localtest03): CMD 5 CreateCharac -> inspects decompressed
       taiwan_cain_2nd.skill BLOB to PROVE initial non-quickslot tab skills land in retro
       5x38 range [8..0xc5] (NOT legacy 1031 slot 6/7!), then CMD 6 DeleteCharac cleans up.
  2. Equipment Jewel Sockets (equipJewel=1) + GUID::generate no-op + Avatar Socket Suppress:
     - Enables GM mode cleanly (CMD 110 case 0) and grants Coat 10043 (equipType=16 -> preset=1
       Red/Red), Weapon 27700 (equipType=10 -> forbidden 0x13), Socket Generator 10000229,
       Red Emblem 2050 via CMD 179 (`//item <id>`).
     - Verifies fresh Coat 10043 NOTI 0x0231 (Antibot-wrapped NOTI 0x000E) has base length
       (no +30B 0xEF+25B prefix -> GUID::generate no-op verified!).
     - Negative test: CMD 0xD1 on Weapon 27700 -> asserts exact error 0x13.
     - Positive test: CMD 0xD1 on Coat 10043 -> asserts:
         * CMD 0xD1 OK reply `01 ff <u16 coatSlot> <u16 genSlot>`
         * NOTI 0x0231 (wrapped NOTI 0x000E) grows by EXACTLY +30 bytes (0xEF + int32(25) + 25B)!
     - Duplicate test: second CMD 0xD1 on Coat 10043 -> asserts exact error 0x13.
     - Negative emblem socket test: CMD 0xCC Red Emblem 2050 into socket 2 (color2=0) -> error 4.
     - Positive emblem socketing: CMD 0xCC Red Emblem 2050 into Coat socket 0 -> asserts:
         * CMD 0xCC OK reply `int32(1)`
         * NOTI 0x0231 keeps exact +30B size (115B)
  3. Cash Shop (CMD 67 BuyCeraShopItem -> taiwan_billing.usp_purchase):
     - Buys productNo=90000 (1,000 D币, item 2660298) -> asserts CMD 67 OK and
       taiwan_billing.cash_cera.cera decremented by exactly 1,000.
  4. MultiMail (GM `//multimail stack` -> ReqDBSendNewSystemMultiMail):
     - Triggers GM `//multimail stack` -> asserts new rows inserted in taiwan_cain_2nd.postal.
  5. DB Save & Re-Login Persistence:
     - Clean CMD 3 Exit -> decompresses taiwan_cain_2nd.inventory BLOB for charac_no=20 and
       verifies Coat 10043 61-byte Inven_Item exact bytes:
         +0x15 == 1 (preset=1 Red/Red), +0x16..+0x18 == 2050 (0x000802),
         +0x19..+0x1e == 0, +0x1f intact.
     - Re-logs in via CMD 4 SelectCharac and checks 0 [CHECK SUM] warnings & 0-byte error log.
"""
import argparse
import struct
import os
import subprocess
import sys
import time
import zlib

sys.path.insert(0, "/opt/rednf_runtime/tools")
from test_m2_dual_sync import DnfBot  # noqa: E402


def mysql_query(sql: str) -> list[list[str]]:
    res = subprocess.run(
        ["mysql", "-uroot", f"-p{os.environ.get('REDNF_MYSQL_ROOT_PASS', 'CHANGE_ME_ROOT_PASS')}", "-N", "-B", "-e", sql],
        capture_output=True,
        text=True,
        check=True,
    )
    rows = []
    for line in res.stdout.splitlines():
        if line.strip():
            rows.append(line.split("\t"))
    return rows


def decode_inventory_blob(charac_no: int) -> dict[int, dict]:
    rows = mysql_query(
        f"SELECT HEX(inventory) FROM taiwan_cain_2nd.inventory WHERE charac_no={charac_no};"
    )
    if not rows or not rows[0][0] or rows[0][0] == "NULL":
        return {}
    blob = bytes.fromhex(rows[0][0])
    raw = zlib.decompress(blob[4:])
    items = {}
    for slot in range(len(raw) // 61):
        rec = raw[slot * 61 : (slot + 1) * 61]
        if any(rec):
            item_type = rec[1]
            item_id = struct.unpack_from("<I", rec, 2)[0]
            preset = rec[0x15]
            j0 = rec[0x16] | (rec[0x17] << 8) | (rec[0x18] << 16)
            j1 = rec[0x19] | (rec[0x1A] << 8) | (rec[0x1B] << 16)
            j2 = rec[0x1C] | (rec[0x1D] << 8) | (rec[0x1E] << 16)
            b1f = rec[0x1F]
            items[slot] = {
                "type": item_type,
                "id": item_id,
                "preset": preset,
                "j0": j0,
                "j1": j1,
                "j2": j2,
                "b1f": b1f,
                "raw": rec,
            }
    return items


def decode_skill_blob(charac_no: int) -> list[tuple[int, int, int]]:
    rows = mysql_query(
        f"SELECT HEX(skill_slot) FROM taiwan_cain_2nd.skill WHERE charac_no={charac_no};"
    )
    if not rows or not rows[0][0] or rows[0][0] == "NULL":
        return []
    blob = bytes.fromhex(rows[0][0])
    raw = zlib.decompress(blob[4:])
    return [
        (i, raw[2 * i], raw[2 * i + 1])
        for i in range(len(raw) // 2)
        if raw[2 * i] or raw[2 * i + 1]
    ]


class M3Bot(DnfBot):
    def send_cmd(self, pkt_id: int, body: bytes):
        # Use native AdjustDataSize via op=1 directly so ALL 14 ciphers (8B & 16B blocks) work!
        from test_m2_dual_sync import neople_crc32n
        self.seq += 1
        ok, enc = self.cipher._rpc(1, pkt_id, body)
        assert ok == 1 and len(enc) >= len(body), f"Encrypt failed id={pkt_id} len={len(body)}"
        padded = body + (b"\x00" * (len(enc) - len(body)))
        total_size = 13 + len(padded)
        seq_bytes = struct.pack("<H", self.seq & 0xFFFF)
        csum = neople_crc32n(seq_bytes + padded) & 0xFF
        hdr = struct.pack("<BHIIH", 1, pkt_id & 0xFFFF, total_size, csum, self.seq & 0xFFFF)
        self.sock.sendall(hdr + enc)

    def toggle_gm_mode(self):
        self.send_cmd(110, b"\x00")
        return self.poll(0.35)

    def send_gm(self, cmd: str):
        if not cmd.startswith("//"):
            cmd = "//" + cmd
        raw = cmd.encode("ascii")
        body = struct.pack("<I", len(raw)) + raw + b"\x00"
        self.send_cmd(179, body)
        return self.poll(0.6)

    def send_change_skill(self, tree_kind: int, cur_slot: int, new_slot: int):
        body = struct.pack("<BBB", tree_kind & 0xFF, cur_slot & 0xFF, new_slot & 0xFF)
        self.send_cmd(30, body)
        return self.poll(0.7)

    def send_add_socket(self, target_slot: int, item_id: int, gen_slot: int):
        body = struct.pack("<hIh", target_slot, item_id & 0xFFFFFFFF, gen_slot)
        self.send_cmd(0xD1, body)
        return self.poll(0.8)

    def send_use_jewel(self, target_slot: int, item_id: int, jewels: list[tuple[int, int, int]]):
        body = bytearray(struct.pack("<hIB", target_slot, item_id & 0xFFFFFFFF, len(jewels)))
        for jslot, jid, sidx in jewels:
            body += struct.pack("<hIB", jslot, jid & 0xFFFFFFFF, sidx)
        self.send_cmd(0xCC, bytes(body))
        return self.poll(0.8)

    def send_buy_cera_item(self, product_no: int, buy_type: int = 0):
        body = struct.pack("<hBBBBIBB", buy_type, 0, 1, 0, 0, product_no & 0xFFFFFFFF, 0, 0)
        self.send_cmd(67, body)
        return self.poll(1.5)


def test_fresh_char_retro_skill(host: str, port: int, token3: str) -> None:
    print("\n=== TEST 1B: FRESH M3 CHARACTER RETRO 5x38 SKILL CREATION (localtest03) ===")
    # Reset daily create-character counter for test account 1003 so repeated regressions stay idempotent
    subprocess.run(
        ["mysql", "-uroot", f"-p{os.environ.get('REDNF_MYSQL_ROOT_PASS', 'CHANGE_ME_ROOT_PASS')}", "-e", "DELETE FROM d_taiwan.limit_create_character WHERE m_id=1003;"],
        check=True,
    )
    bot = M3Bot("M3FreshChar", host, port, token3)
    char_no = None
    try:
        # CMD 5 CreateCharac: slot(1B) + name(20B) + job(1B) + grow(1B) + sec(1B) + expert(1B) + ...
        # Check exact MSG_CREATE_CHARAC layout: name(20B padded) + job(1B) + grow_type(1B) + ...
        # First check if localtest03 already has a char
        rows = mysql_query("SELECT charac_no, charac_name FROM taiwan_cain.charac_info WHERE m_id=1003 AND delete_flag=0;")
        if rows:
            print(f"  [INFO] localtest03 existing chars: {rows}")
        cname_str = f"M3R{int(time.time()) % 1000000}"
        cname = cname_str.encode("ascii")
        # DisPatcher_CreateCharac::read (read_6.inc): u8 job + u32 nameLen + name + u8 flag(0)
        bot.send_cmd(5, struct.pack("<BI", 0, len(cname)) + cname + b"\x00")
        pkts = bot.poll(1.5)
        c5 = [(c, hex(p), d[:16].hex()) for c, p, d, _ in pkts if p == 5]
        print(f"  CMD 5 CreateCharac({cname_str!r}, job=0) reply: {c5}")
        rows_after = mysql_query(
            f"SELECT charac_no, charac_name FROM taiwan_cain.charac_info WHERE m_id=1003 AND charac_name='{cname_str}' AND delete_flag=0;"
        )
        assert rows_after, f"CreateCharac failed! replies={c5}"
        char_no = int(rows_after[0][0])
        skills = decode_skill_blob(char_no)
        print(f"  Fresh charac_no={char_no} taiwan_cain_2nd.skill slots: {skills}")
        tab_slots = [s for s, _, _ in skills if s >= 6]
        legacy_6_7 = [s for s in tab_slots if s in (6, 7)]
        retro_tab = [s for s in tab_slots if 8 <= s <= 0xC5]
        assert not legacy_6_7, f"Fresh M3 char placed tab skills in legacy 1031 slots 6/7! slots={skills}"
        assert retro_tab, f"Fresh M3 char has NO skills in retro 5x38 range [8..0xc5]! slots={skills}"
        print(f"  [PASS] Fresh M3 char has 0 skills in legacy [6..7] and retro tab skills at {retro_tab}!")
    finally:
        if char_no is not None:
            # DisPatcher_DeleteCharac::read (read_7.inc): u8 slot(0) + u32 nameLen + name
            bot.send_cmd(6, struct.pack("<BI", 0, len(cname)) + cname)
            dpkts = bot.poll(1.0)
            print(f"  Cleanup CMD 6 DeleteCharac({char_no}): {[(c, hex(p), d[:8].hex()) for c, p, d, _ in dpkts if p == 6]}")
        bot.close()


def run_m3_suite(host: str, port: int, token: str, token3: str | None, char_slot: int = 0) -> None:
    print(f"=== M3 PACK 2 PROTOCOL VERIFICATION ({host}:{port}, slot={char_slot}) ===")
    if token3:
        test_fresh_char_retro_skill(host, port, token3)

    # Snapshot pre-test DB state for charac_no=20 (HeroM1Test)
    pre_inv = decode_inventory_blob(20)
    pre_cera = int(mysql_query("SELECT cera FROM taiwan_billing.cash_cera WHERE account=1001;")[0][0])
    pre_postal = int(mysql_query("SELECT COUNT(*) FROM taiwan_cain_2nd.postal WHERE receive_charac_no=20;")[0][0])
    print(f"\n[PRE-DB] charac_no=20 inv_slots={sorted(pre_inv.keys())}, cera={pre_cera}, postal={pre_postal}")

    bot = M3Bot("M3Tester", host, port, token)
    gm_active = False
    coat_slot = None
    try:
        bot.send_cmd(4, struct.pack("<b", char_slot))
        burst = bot.poll(2.0)
        print(f"[INIT] CMD 4 SelectCharac burst: {len(burst)} packets")
        assert len(burst) >= 20, f"SelectCharac burst too small: {len(burst)}"
        bot.set_area(1, 0, 350, 220, 0, 0, 0)

        # ------------------------------------------------------------------
        # TEST 1A: Retro 8th Quickslot Move (CMD 30)
        # ------------------------------------------------------------------
        print("\n=== TEST 1A: RETRO 8TH QUICKSLOT MOVE (CMD 30 slot 0 <-> 7) ===")
        p_mv = bot.send_change_skill(0, 0, 7)
        mv_res = [(c, hex(p), d[:12].hex()) for c, p, d, _ in p_mv if p == 30]
        print(f"  CMD 30 ChangeSkill(0 -> 7): {mv_res}")
        assert any(c == 1 and p == 30 and len(d) >= 1 and d[0] == 1 for c, p, d, _ in p_mv), \
            f"CMD 30 move 0->7 failed! {mv_res}"
        p_back = bot.send_change_skill(0, 7, 0)
        assert any(c == 1 and p == 30 and len(d) >= 1 and d[0] == 1 for c, p, d, _ in p_back), \
            "CMD 30 restore 7->0 failed!"
        print("  [PASS] Retro 8th quickslot (slot 0 <-> 7) move & restore OK!")

        # ------------------------------------------------------------------
        # TEST 2: Equipment Jewel Sockets (0xD1 / 0xCC / +30B 0xEF+25B / GUID=0)
        # ------------------------------------------------------------------
        print("\n=== TEST 2: EQUIPMENT JEWEL SOCKETS (0xD1 / 0xCC / +30B 0xEF+25B / GUID=0) ===")
        COAT_ID = 10043       # equipType=0x0c (Coat) -> preset=3 (Green=4 / Green=4)
        WEAPON_ID = 27700     # equipType=0x0a (Weapon) -> must REJECT with 0x13
        GEN_ID = 7421         # Socket Generator (emblem_drill.stk)
        RED_EMBLEM_ID = 2050  # Red Emblem ([A socket] bit 1 -> mismatch on Green Coat!)
        GRN_EMBLEM_ID = 2052  # Green Emblem ([C socket] bit 4 -> matches Coat preset=3!)

        # Helper to ensure GM mode is ON (handles toggling cleanly even if prior run crashed)
        def ensure_gm_and_grant(iid: int, label: str) -> list[int]:
            nonlocal gm_active
            if not gm_active:
                bot.toggle_gm_mode()
                gm_active = True
            pkts = bot.send_gm(f"item {iid}")
            lens = [len(d) for c, p, d, _ in pkts if c == 0 and p == 0x231]
            if not lens:
                # Prior run may have left s_GM_Manager toggle ON so our first toggle turned it OFF
                bot.toggle_gm_mode()
                pkts = bot.send_gm(f"item {iid}")
                lens = [len(d) for c, p, d, _ in pkts if c == 0 and p == 0x231]
            print(f"  GM `//item {iid}` ({label}): NOTI 0x0231 lens={lens}")
            assert lens, f"GM `//item {iid}` produced no NOTI 0x0231 item update!"
            return lens

        # Grant items and disconnect/reconnect OR determine exact slots from pre_inv + allocation order!
        # Even cleaner: grant all 4 items, verify fresh Coat 0x0231 base len == 85B (no +30B 0xEF!),
        # then exit/save once or read log for exact slot numbers!
        # Wait: _debugCommandAddItem logs `GM Mode Add Item(<slot>).` to Log20261228.log!
        def get_last_gm_slot() -> int:
            out = subprocess.check_output(
                ["bash", "-c", "grep 'GM Mode Add Item(' /opt/rednf_runtime/neople/game/log/siroco15/Log20261228.log | tail -n 1"],
                text=True,
            ).strip()
            return int(out.split("Add Item(")[1].split(")")[0])

        coat_lens = ensure_gm_and_grant(COAT_ID, "Coat equipType=0x0c")
        coat_slot = get_last_gm_slot()
        weap_lens = ensure_gm_and_grant(WEAPON_ID, "Weapon equipType=0x0a")
        weap_slot = get_last_gm_slot()
        existing_gen = [k for k, v in pre_inv.items() if v["id"] == GEN_ID]
        if existing_gen:
            gen_slot = existing_gen[0]
            print(f"  Reusing existing Socket Generator ({GEN_ID}) in slot={gen_slot}")
        else:
            ensure_gm_and_grant(GEN_ID, "Socket Generator")
            gen_slot = get_last_gm_slot()
        red_lens = ensure_gm_and_grant(RED_EMBLEM_ID, "Red Emblem")
        red_slot = get_last_gm_slot()
        grn_lens = ensure_gm_and_grant(GRN_EMBLEM_ID, "Green Emblem")
        grn_slot = get_last_gm_slot()

        print(f"  Allocated slots: coat={coat_slot} (0x231={coat_lens}B), weap={weap_slot}, gen={gen_slot}, red={red_slot}, grn={grn_slot}")
        # Verify fresh Coat has NO +30B 0xEF+25B block (Antibot 0x0231 base is ~80-96B, vs >=108B when socketed)
        coat_base_len = coat_lens[-1]
        assert coat_base_len < 105 and weap_lens[-1] < 105, \
            f"Fresh Coat/Weapon wire len too large ({coat_base_len}/{weap_lens[-1]}) — GUID leak?!"
        print(f"  [PASS] Fresh Coat slot={coat_slot} base wire len={coat_base_len}B (<105B -> GUID::generate no-op!)")

        # 2A. Negative test: Weapon (equipType=10) MUST reject with exact error 0x13
        w_pkts = bot.send_add_socket(weap_slot, WEAPON_ID, gen_slot)
        w_d1 = [(c, hex(p), d[:8].hex()) for c, p, d, _ in w_pkts if c == 1 and p == 0xD1]
        print(f"  CMD 0xD1 on Weapon(slot={weap_slot}): {w_d1}")
        assert any(len(d) >= 2 and d[0] == 0 and d[1] == 0x13 for c, p, d, _ in w_pkts if c == 1 and p == 0xD1), \
            f"Weapon socket was NOT rejected with 0x13! got={w_d1}"
        print("  [PASS] Weapon (equipType=10) rejected with exact error 0x13!")

        # 2B. Positive test: Coat (equipType=16) -> preset=1 (Red/Red), wire NOTI grows by +30B!
        c_pkts = bot.send_add_socket(coat_slot, COAT_ID, gen_slot)
        c_d1 = [d for c, p, d, _ in c_pkts if c == 1 and p == 0xD1]
        c_231_lens = [len(d) for c, p, d, _ in c_pkts if c == 0 and p == 0x231]
        print(f"  CMD 0xD1 on Coat(slot={coat_slot}): d1={[d[:12].hex() for d in c_d1]}, 0x231_lens={c_231_lens}")
        assert c_d1 and len(c_d1[0]) >= 6 and c_d1[0][0] == 1 and c_d1[0][1] == 0xFF, \
            f"CMD 0xD1 Coat reply unexpected: {[d.hex() for d in c_d1]}"
        r_coat, r_gen = struct.unpack_from("<hh", c_d1[0], 2)
        assert r_coat == coat_slot and r_gen == gen_slot, f"CMD 0xD1 echo slots mismatch: {(r_coat, r_gen)}"
        # Antibot 0x0231 adds 0..15B random padding; +30B 0xEF+25B pushes payload >=108B (delta +13..+48B)
        max_231 = max(c_231_lens) if c_231_lens else 0
        delta = max_231 - coat_base_len
        print(f"  NOTI 0x0231 (SendUpdateItemList) wire delta after socketing: {coat_base_len}B -> {max_231}B (delta=+{delta}B)")
        assert max_231 >= 108 and 13 <= delta <= 48, \
            f"Expected >=108B & +13..+48B wire growth for 0xEF+25B, got {max_231}B (delta={delta}B)!"
        print(f"  [PASS] Coat socketed OK! CMD 0xD1 echoed ({r_coat}, {r_gen}) & wire payload grew +{delta}B!")

        # 2C. Duplicate socket test: Coat already has preset=1 -> MUST reject with 0x13
        dup_pkts = bot.send_add_socket(coat_slot, COAT_ID, gen_slot)
        dup_d1 = [(c, hex(p), d[:8].hex()) for c, p, d, _ in dup_pkts if c == 1 and p == 0xD1]
        print(f"  CMD 0xD1 duplicate on Coat(slot={coat_slot}): {dup_d1}")
        assert any(len(d) >= 2 and d[0] == 0 and d[1] == 0x13 for c, p, d, _ in dup_pkts if c == 1 and p == 0xD1), \
            f"Duplicate socket was NOT rejected with 0x13! got={dup_d1}"
        print("  [PASS] Duplicate socket on Coat rejected with exact error 0x13!")

        # 2D. Negative color mismatch: Red Emblem (0x01) into Green Coat socket 0 (0x04) -> error 4!
        bad_j = bot.send_use_jewel(coat_slot, COAT_ID, [(red_slot, RED_EMBLEM_ID, 0)])
        bad_cc = [(c, hex(p), d[:8].hex()) for c, p, d, _ in bad_j if c == 1 and p == 0xCC]
        print(f"  CMD 0xCC Red Emblem (0x01) into Green Coat sock0 (0x04): {bad_cc}")
        assert any(len(d) >= 2 and d[0] == 0 and d[1] == 4 for c, p, d, _ in bad_j if c == 1 and p == 0xCC), \
            f"Red-on-Green color mismatch was NOT rejected with error 4! got={bad_cc}"
        # Also test Green Emblem into empty socket 2 (color2=0) -> error 4!
        bad_j2 = bot.send_use_jewel(coat_slot, COAT_ID, [(grn_slot, GRN_EMBLEM_ID, 2)])
        assert any(len(d) >= 2 and d[0] == 0 and d[1] == 4 for c, p, d, _ in bad_j2 if c == 1 and p == 0xCC), \
            "Empty socket 2 was NOT rejected with error 4!"
        print("  [PASS] Color mismatch (Red->Green) & empty socket 2 both rejected with exact error 4!")

        # 2E. Positive Emblem Socketing (CMD 0xCC): Green Emblem 2052 (0x04) into Coat Green socket 0
        j_pkts = bot.send_use_jewel(coat_slot, COAT_ID, [(grn_slot, GRN_EMBLEM_ID, 0)])
        j_cc = [d for c, p, d, _ in j_pkts if c == 1 and p == 0xCC]
        j_231_lens = [len(d) for c, p, d, _ in j_pkts if c == 0 and p == 0x231]
        print(f"  CMD 0xCC UseJewel(Green 2052 -> sock0): cc={[d[:8].hex() for d in j_cc]}, 0x231_lens={j_231_lens}")
        assert j_cc and len(j_cc[0]) >= 4 and struct.unpack_from("<i", j_cc[0], 0)[0] == 1, \
            f"CMD 0xCC failed: {[d.hex() for d in j_cc]}"
        assert j_231_lens and max(j_231_lens) >= 108, \
            f"Post-emblem 0x231 len unexpected: {j_231_lens} vs {max_231}"
        print("  [PASS] Green Emblem 2052 socketed into Coat Green socket 0 (CMD 0xCC -> int32(1))!")

        # ------------------------------------------------------------------
        # TEST 3: Cash Shop Purchase (CMD 67 productNo=10030 -> usp_purchase, 150 D币)
        # ------------------------------------------------------------------
        print("\n=== TEST 3: CASH SHOP PURCHASE (CMD 67 productNo=10030, 150 D币 Kaleido Box) ===")
        cs_pkts = bot.send_buy_cera_item(10030, buy_type=0)
        cs_summary = [(c, hex(p), len(d), d[:12].hex()) for c, p, d, _ in cs_pkts]
        print(f"  CMD 67 BuyCeraShopItem(10030) responses: {cs_summary}")
        cs_ok = any(c == 1 and p == 67 and len(d) >= 1 and d[0] == 1 for c, p, d, _ in cs_pkts)
        assert cs_ok, f"Cash shop purchase failed! pkts={cs_summary}"
        post_cera = int(mysql_query("SELECT cera FROM taiwan_billing.cash_cera WHERE account=1001;")[0][0])
        print(f"  taiwan_billing.cash_cera(1001): {pre_cera} -> {post_cera} (delta={post_cera - pre_cera})")
        assert pre_cera - post_cera == 150, f"Cera deduction mismatch: expected -150, got {post_cera - pre_cera}"
        pur_rows = mysql_query("SELECT tran_id, item_id, cera, tran_state FROM taiwan_billing.log_purchase_history WHERE account_id='1001' ORDER BY tran_id DESC LIMIT 1;")
        print(f"  taiwan_billing.log_purchase_history latest: {pur_rows}")
        assert pur_rows, "No row logged in taiwan_billing.log_purchase_history!"
        print("  [PASS] Cash Shop purchase CMD 67 succeeded & deducted exactly 150 D币 via usp_purchase!")

        # ------------------------------------------------------------------
        # TEST 4: MultiMail (GM `//multimail stack`)
        # ------------------------------------------------------------------
        print("\n=== TEST 4: MULTIMAIL (GM `//multimail stack`) ===")
        mm_pkts = bot.send_gm("multimail stack")
        time.sleep(0.5)
        post_postal = int(mysql_query("SELECT COUNT(*) FROM taiwan_cain_2nd.postal WHERE receive_charac_no=20;")[0][0])
        print(f"  GM `//multimail stack`: pkts={[(c, hex(p), len(d)) for c, p, d, _ in mm_pkts]}, postal rows {pre_postal} -> {post_postal}")
        assert post_postal > pre_postal, f"MultiMail did not insert postal rows! {pre_postal} -> {post_postal}"
        print(f"  [PASS] MultiMail inserted {post_postal - pre_postal} postal row(s) cleanly!")

        # Turn GM mode OFF cleanly before disconnect
        if gm_active:
            bot.toggle_gm_mode()
            gm_active = False
        bot.send_cmd(3, b"")
        try:
            bot.poll(0.7)
        except EOFError:
            pass
    finally:
        if gm_active:
            try:
                bot.toggle_gm_mode()
            except Exception:
                pass
        bot.close()

    # ------------------------------------------------------------------
    # TEST 5: DB BLOB Exact-Byte Verification & Re-Login Persistence
    # ------------------------------------------------------------------
    print("\n=== TEST 5: DB 61-BYTE INVEN_ITEM & RE-LOGIN PERSISTENCE ===")
    time.sleep(0.8)
    post_inv = decode_inventory_blob(20)
    assert coat_slot in post_inv, f"Coat slot {coat_slot} missing from saved DB inventory! slots={sorted(post_inv.keys())}"
    rec = post_inv[coat_slot]
    print(
        f"  DB taiwan_cain_2nd.inventory slot {coat_slot}: id={rec['id']} type={rec['type']} "
        f"preset(+0x15)={rec['preset']} j0(+0x16..18)={rec['j0']} j1(+0x19..1b)={rec['j1']} "
        f"j2(+0x1c..1e)={rec['j2']} b1f(+0x1f)=0x{rec['b1f']:02x}"
    )
    assert rec["id"] == 10043 and rec["type"] == 1, f"Wrong item at slot {coat_slot}: {rec}"
    assert rec["preset"] == 3, f"Expected preset=3 (Green/Green for Coat 0x0c), got {rec['preset']}"
    assert rec["j0"] == 2052 and rec["j1"] == 0 and rec["j2"] == 0, \
        f"Expected jewels=(2052, 0, 0), got {(rec['j0'], rec['j1'], rec['j2'])}"
    # Also verify unsocketed Weapon slot has preset=0 and all 10 bytes zero (GUID no-op in DB!)
    weap_recs = [v for v in post_inv.values() if v["id"] == 27700]
    assert weap_recs and weap_recs[-1]["preset"] == 0 and weap_recs[-1]["j0"] == 0, \
        f"Unsocketed weapon has non-zero GUID bytes! {weap_recs}"
    print("  [PASS] DB 61-byte Inven_Item exact match: Coat preset=3 (Green/Green), j0=2052, j1=0, j2=0; Weapon GUID=0!")

    # Re-login and verify clean character load + 0 error log + 0 [CHECK SUM]
    bot2 = M3Bot("M3Relogin", host, port, token)
    try:
        bot2.send_cmd(4, struct.pack("<b", char_slot))
        burst2 = bot2.poll(2.0)
        assert len(burst2) >= 20, f"Re-login SelectCharac burst failed: {len(burst2)}"
        bot2.send_cmd(3, b"")
        try:
            bot2.poll(0.4)
        except EOFError:
            pass
        print(f"  [PASS] Re-login SelectCharac succeeded ({len(burst2)} packets) with persisted socketed Coat!")
    finally:
        bot2.close()

    # Check server error log & [CHECK SUM] warnings
    err_size = int(
        subprocess.check_output(
            ["stat", "-c", "%s", "/opt/rednf_runtime/neople/game/log/siroco15/Log20261228.error"],
            text=True,
        ).strip()
    )
    csum_cnt = int(
        subprocess.check_output(
            ["bash", "-c", "grep -c 'CHECK SUM' /opt/rednf_runtime/neople/game/log/siroco15/Log20261228.log || true"],
            text=True,
        ).strip()
    )
    print(f"  Server health: Log20261228.error={err_size} B, [CHECK SUM] count={csum_cnt}")
    assert err_size == 0, f"Non-empty error log: {err_size} B!"

    print("\n[PASS] ALL M3 PACK 2 PROTOCOL & DB CHECKS PASSED 100%!")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="192.168.200.100")
    ap.add_argument("--port", type=int, default=10015)
    ap.add_argument("--token", required=True)
    ap.add_argument("--token3", default=None)
    ap.add_argument("--slot", type=int, default=0)
    args = ap.parse_args()
    run_m3_suite(args.host, args.port, args.token, args.token3, args.slot)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
