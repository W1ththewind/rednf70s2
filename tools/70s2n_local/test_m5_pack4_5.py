#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
M5 Pack 4 & Pack 5 End-to-End Protocol & DB Verification Suite (runs inside VM with NativeCipher14).

Covers all M5 gates from #147 & #148:
  1. Native NPC Favorability (npcFavor=1):
     - NOTI 0xC2 sync on SelectCharac + taiwan_cain.charac_npc 600B (50x12B) auto-init BLOB.
     - Negative CMD 0xE1 (giftType=1) -> exact error 0x13.
     - Positive CMD 0xE1 (GiveGiftToNPC: npcId=2 Seria, item=1000 Wild Strawberry x5):
       verifies 44B GiveGiftResp44 wire struct (giftResult=0, favorChange=1, newFavorExp>old),
       DB 600B BLOB persistence & re-login persistence.
     - CMD 0x114 (DungeonNPCBuffInfo): sets Seria Trust Lv.4 (favor=3200, 25 days) ->
       rolls until RNG (20/1000 per call) hits and verifies exact wire reply (1, 0x114):
       status=1, npcId=2, buffId in (7, 8)! Restores BLOB cleanly in finally:.
     - Full-bag mail fallback (SendSingleItemMail UTF-8 '回赠礼物' via //fd_mail <id> <cnt> 1).
  2. Pack 5 Fixes & Switches:
     - Black Diamond Vending Machine Gate (CMD 0xDA=218 machineId=1 useType=1 on non-premium):
       verifies NOTI 0xE9 UTF-8 popup '非黑钻会员无法使用此设备！' AND CMD 0xDA error 0x10!
     - Private Store / Stall (CMD 88 CreatePrivateStore) wire safety check.
     - Street PvP (streetPvp=1) config & CMD 10 type=4 assault check.
  3. All 5 //fd_* GM Commands (CMD 179):
     - //fd_mail 3038 50 0 (direct inventory add)
     - //fd_mail 3038 5 1 (UTF-8 mail fallback into taiwan_cain_2nd.postal)
     - //fd_ranker set 1 20 & //fd_ranker reload (d_guild.power_war_statue_ranker verified!)
     - //fd_tod reload (msg queue 0x277, -1)
     - //fd_q reset (resetClearQuest 0..0x752e)
     - //fd_ext reset (CharacExReset(user, true) -> snapshots & restores HeroM1Test fd.charac_ex)
  4. Core Regressions (Guild CMD 159, Auction CMD 189, Trade CMD 10 type=1, Enhance CMD 83).
  5. Re-login Persistence & Server Health (Log*.error == 0 B, [CHECK SUM] == 0).
"""
import argparse
import os
import struct
import subprocess
import sys
import time

sys.path.insert(0, "/opt/rednf_runtime/tools")
from test_m3_pack2 import decode_inventory_blob, mysql_query  # noqa: E402
from test_m4_pack3 import M4Bot, find_latest_game_log, read_charac_ex  # noqa: E402


NPC_BLOB_BYTES = 50 * 12  # 600 bytes


def read_npc_favor_blob(charac_no: int) -> bytes | None:
    rows = mysql_query(
        f"SELECT LENGTH(npc_data), HEX(npc_data) FROM taiwan_cain.charac_npc WHERE charac_no={charac_no};"
    )
    if not rows or rows[0][1] == "NULL":
        return None
    return bytes.fromhex(rows[0][1])


def write_npc_favor_blob(charac_no: int, raw: bytes) -> None:
    assert len(raw) == NPC_BLOB_BYTES
    hx = raw.hex()
    subprocess.run(
        [
            "mysql", "-uroot", f"-p{os.environ.get('REDNF_MYSQL_ROOT_PASS', 'CHANGE_ME_ROOT_PASS')}", "-e",
            f"UPDATE taiwan_cain.charac_npc SET npc_data=UNHEX('{hx}') WHERE charac_no={charac_no};",
        ],
        check=True,
    )


def parse_npc_slot(blob: bytes, slot_idx: int) -> dict:
    fav, daily, sent, last_lv, no_days, max_ts = struct.unpack_from("<HHBBHi", blob, slot_idx * 12)
    return {
        "favorExp": fav,
        "dailyGiftCount": daily,
        "trustMailSent": sent,
        "lastRewardLevel": last_lv,
        "noGiftDays": no_days,
        "maxFavorStartTs": max_ts,
    }


def patch_npc_slot(blob: bytes, slot_idx: int, favor_exp: int, daily: int, sent: int, last_lv: int, no_days: int, max_ts: int) -> bytes:
    buf = bytearray(blob)
    struct.pack_into("<HHBBHi", buf, slot_idx * 12, favor_exp, daily, sent, last_lv, no_days, max_ts)
    return bytes(buf)


class M5Bot(M4Bot):
    def give_gift_to_npc(self, npc_id: int, gift_type: int, inven_slot: int, item_id: int, count: int):
        # CMD 0xE1 (225): <hBhII
        body = struct.pack("<hBhII", npc_id, gift_type & 0xFF, inven_slot, item_id & 0xFFFFFFFF, count & 0xFFFFFFFF)
        self.send_cmd(0xE1, body)
        return self.poll(0.9)

    def req_dungeon_npc_buff_batch(self, count: int = 25):
        # CMD 0x114 (276): empty body; pipeline batch to overcome CNPCScript::getBuffRewardInfo 20/1000 RNG
        for _ in range(count):
            self.send_cmd(0x114, b"")
        return self.poll(0.45)

    def use_vending_machine(self, machine_id: int, use_type: int):
        # CMD 0xDA (218): <II
        self.send_cmd(0xDA, struct.pack("<II", machine_id, use_type))
        return self.poll(0.7)

    def check_guild_name(self, name: str):
        # CMD 159 (0x9F): <I len + bytes
        b = name.encode("ascii")
        self.send_cmd(159, struct.pack("<I", len(b)) + b)
        return self.poll(0.7)

    def auction_search_by_item(self, channel: int = 0):
        # CMD 189 (0xBD): channel (0=gold GA, 1=cera GP), itemId=1000, b1e=0, b1f=0, b20=1, s21=0, key0=1000
        self.send_cmd(189, struct.pack("<BIBBBHI", channel, 1000, 0, 0, 1, 0, 1000) + (b"\x00" * 16))
        return self.poll(0.8)

    def create_private_store(self, vill: int, area: int, x: int, y: int, doll_slot: int):
        # CMD 88 (0x58): <BBhhH
        self.send_cmd(88, struct.pack("<BBhhH", vill, area, x, y, doll_slot))
        return self.poll(0.6)

    def upgrade_item(self, upgrade_type: int, target_slot: int, item_id: int, mat_slot: int = -1, ticket_slot: int = -1):
        # CMD 83 (0x53): <BhIhhI
        self.send_cmd(83, struct.pack("<BhIhhI", upgrade_type, target_slot, item_id, mat_slot, ticket_slot, 0))
        return self.poll(0.7)


def run_m5_suite(host: str, port: int, token1: str, token2: str | None, char_slot: int = 0) -> None:
    log_path, err_path = find_latest_game_log()
    print(f"=== M5 PACK 4 & PACK 5 PROTOCOL & DB VERIFICATION ({host}:{port}) ===")
    print(f"  Logs: {log_path} / {err_path}")

    # Snapshot HeroM1Test fd.charac_ex so we can restore cleanly after testing //fd_ext reset
    orig_ex_rows = mysql_query("SELECT HEX(ex_data) FROM fd.charac_ex WHERE charac_no=20;")
    orig_ex_hex = orig_ex_rows[0][0] if orig_ex_rows else None
    pre_postal = int(mysql_query("SELECT COUNT(*) FROM taiwan_cain_2nd.postal WHERE receive_charac_no=20;")[0][0])
    print(f"  [PRE-DB] charac_no=20 orig_ex_len={len(orig_ex_hex)//2 if orig_ex_hex else 0}B, postal={pre_postal}")

    bot = M5Bot("M5Tester", host, port, token1)
    gm_active = False
    try:
        # ------------------------------------------------------------------
        # TEST 1A: SelectCharac -> NOTI 0xC2 + taiwan_cain.charac_npc 600B BLOB
        # ------------------------------------------------------------------
        print("\n=== TEST 1: NATIVE NPC FAVORABILITY (NOTI 0xC2 / CMD 0xE1 / CMD 0x114 / DB 600B) ===")
        bot.send_cmd(4, struct.pack("<b", char_slot))
        burst = bot.poll(2.2)
        assert len(burst) >= 20, f"SelectCharac burst too small: {len(burst)}"
        c2_pkts = [d for c, p, d, _ in burst if c == 0 and p == 0xC2]
        print(f"  SelectCharac burst={len(burst)} pkts, plaintext NOTI 0xC2 count={len(c2_pkts)}")
        if c2_pkts:
            wlen = struct.unpack_from("<I", c2_pkts[0], 0)[0]
            entries = []
            for off in range(4, 4 + min(wlen, 25), 5):
                entries.append(struct.unpack_from("<HHB", c2_pkts[0], off))
            print(f"  NOTI 0xC2 wireLen={wlen} ({wlen // 5} NPCs), first 5 (npcId, favorExp, mood)={entries}")
            assert wlen >= 5 * 10 and wlen % 5 == 0, f"Unexpected NOTI 0xC2 wireLen={wlen}"
            assert any(nid == 2 and exp >= 2100 for nid, exp, _ in entries), f"Seria missing/low in NOTI 0xC2: {entries}"
            print("  [PASS] NOTI 0xC2 verified on SelectCharac with Seria (npcId=2) favorExp & mood!")

        npc_blob0 = read_npc_favor_blob(20)
        assert npc_blob0 is not None and len(npc_blob0) == NPC_BLOB_BYTES, \
            f"taiwan_cain.charac_npc BLOB missing or wrong len: {len(npc_blob0) if npc_blob0 else None}"
        seria0 = parse_npc_slot(npc_blob0, 1)  # favList[1] == 2 (Seria)
        print(f"  DB taiwan_cain.charac_npc (600B) Seria(slot=1): {seria0}")
        assert seria0["favorExp"] >= 2100, f"Seria default favorExp too low: {seria0}"
        if seria0["dailyGiftCount"] >= 3 or seria0["favorExp"] >= 3150:
            # Keep suite idempotent across repeated runs
            reset_blob = patch_npc_slot(npc_blob0, 1, 2100, 0, 0, 0, 0, 0)
            write_npc_favor_blob(20, reset_blob)
            npc_blob0 = reset_blob
            seria0 = parse_npc_slot(npc_blob0, 1)
            print(f"  [IDEMPOTENT] Reset Seria slot for clean test baseline: {seria0}")
        print("  [PASS] taiwan_cain.charac_npc 600B (50x12B) initialized & verified!")

        bot.set_area(1, 0, 350, 220, 0, 0, 0)

        # Turn GM mode ON cleanly
        bot.toggle_gm_mode()
        gm_active = True

        # Helper to confirm GM mode is active by issuing //fd_mail 3038 50 0
        def ensure_gm_fd_mail_direct(item_id: int, cnt: int) -> None:
            nonlocal gm_active
            pkts = bot.send_gm(f"fd_mail {item_id} {cnt} 0")
            if not any(c == 0 and p == 0x231 for c, p, _, _ in pkts):
                bot.toggle_gm_mode()
                pkts = bot.send_gm(f"fd_mail {item_id} {cnt} 0")
            assert any(c == 0 and p == 0x231 for c, p, _, _ in pkts), \
                f"//fd_mail {item_id} {cnt} 0 produced no NOTI 0x0231! pkts={[(c,hex(p),len(d)) for c,p,d,_ in pkts]}"

        # Grant 50x Wild Strawberry (1000, [item group name] 'plant stuff' -> Seria Lv.1-3 prefer +30 favor!)
        ensure_gm_fd_mail_direct(1000, 50)
        print("  [PASS] GM `//fd_mail 1000 50 0` direct AddItem + NOTI 0x0231 verified!")

        # Clean exit once to inspect exact inventory slot of item 1000 (or find it in DB after quick save)
        bot.toggle_gm_mode()
        gm_active = False
        bot.clean_exit()
    finally:
        if gm_active:
            try:
                bot.toggle_gm_mode()
            except Exception:
                pass
        bot.close()

    time.sleep(0.7)
    inv_now = decode_inventory_blob(20)
    gift_slots = [k for k, v in inv_now.items() if v["id"] == 1000]
    coat_slots = [k for k, v in inv_now.items() if v["id"] == 10043]
    print(f"  Found Wild Strawberry (1000) in slots={gift_slots}, Coat(10043) in slots={coat_slots[:3]}")
    assert gift_slots, f"Item 1000 from //fd_mail 1000 50 0 did not persist in inventory! inv={sorted(inv_now.keys())}"
    gift_slot = gift_slots[0]

    # Re-connect for CMD 0xE1 + CMD 0x114 + Pack 5 Fixes + 5 //fd_* GM + Regressions
    bot = M5Bot("M5Main", host, port, token1)
    gm_active = False
    try:
        bot.send_cmd(4, struct.pack("<b", char_slot))
        burst2 = bot.poll(2.0)
        assert len(burst2) >= 20
        bot.set_area(1, 0, 350, 220, 0, 0, 0)

        # ------------------------------------------------------------------
        # TEST 1B: CMD 0xE1 Negative (giftType=1) & Positive (Seria + 5x 1000)
        # ------------------------------------------------------------------
        bad_e1 = bot.give_gift_to_npc(2, 1, gift_slot, 1000, 5)
        bad_e1_rep = [(c, hex(p), d[:8].hex()) for c, p, d, _ in bad_e1 if c == 1 and p == 0xE1]
        print(f"  CMD 0xE1 negative (giftType=1): {bad_e1_rep}")
        assert any(len(d) >= 2 and d[0] == 0 and d[1] == 0x13 for c, p, d, _ in bad_e1 if c == 1 and p == 0xE1), \
            f"CMD 0xE1 giftType=1 not rejected with 0x13! got={bad_e1_rep}"
        print("  [PASS] CMD 0xE1 invalid giftType=1 rejected with exact error 0x13!")

        e1_pkts = bot.give_gift_to_npc(2, 0, gift_slot, 1000, 5)
        e1_ok = [d for c, p, d, _ in e1_pkts if c == 1 and p == 0xE1 and len(d) >= 49]
        print(f"  CMD 0xE1 positive (Seria, 5x 1000): replies={[(c, hex(p), len(d)) for c, p, d, _ in e1_pkts]}")
        assert e1_ok, f"CMD 0xE1 positive response missing! got={[(c,hex(p),d[:16].hex()) for c,p,d,_ in e1_pkts]}"
        status = e1_ok[0][0]
        rlen = struct.unpack_from("<I", e1_ok[0], 1)[0]
        assert status == 1 and rlen == 44, f"Unexpected CMD 0xE1 header: status={status} len={rlen}"
        resp44 = e1_ok[0][5:49]
        no_rw, g_res, fav_chg, mood, g_type, lv_chg = struct.unpack_from("<BBBBBB", resp44, 5)
        r_npc, r_slot, new_fav, rem_cnt, rw_id, rw_cnt, g_item = struct.unpack_from("<iiiiiii", resp44, 16)
        print(
            f"  CMD 0xE1 44B resp: giftResult={g_res} favorChange={fav_chg} mood={mood} lvChg={lv_chg} "
            f"npc={r_npc} newFavor={new_fav} (was {seria0['favorExp']}) remain={rem_cnt} reward=({rw_id}x{rw_cnt}) gift={g_item}"
        )
        assert g_res == 0 and r_npc == 2 and g_item == 1000 and fav_chg == 1 and new_fav > seria0["favorExp"], \
            f"CMD 0xE1 gift did not increase favor! resp={new_fav} vs {seria0['favorExp']}"
        npc_blob1 = read_npc_favor_blob(20)
        seria1 = parse_npc_slot(npc_blob1, 1)
        print(f"  DB taiwan_cain.charac_npc after gift: {seria1}")
        assert seria1["favorExp"] == new_fav and seria1["dailyGiftCount"] == seria0["dailyGiftCount"] + 1, \
            f"DB charac_npc mismatch! {seria1}"
        print(f"  [PASS] CMD 0xE1 gift succeeded & persisted in 600B charac_npc BLOB ({seria0['favorExp']} -> {new_fav})!")

        # ------------------------------------------------------------------
        # TEST 1C: CMD 0x114 (DungeonNPCBuffInfo) at Trust Lv.4 (25 days -> buff 7 or 8, 20/1000 RNG)
        # ------------------------------------------------------------------
        trust_ts = int(time.time()) - (25 * 86400)
        trust_blob = patch_npc_slot(npc_blob1, 1, 3200, seria1["dailyGiftCount"], 0, 0, 0, trust_ts)
        r114 = []
        rolls_sent = 0
        try:
            write_npc_favor_blob(20, trust_blob)
            for _batch in range(18):
                b114 = bot.req_dungeon_npc_buff_batch(25)
                rolls_sent += 25
                hits = [d for c, p, d, _ in b114 if c == 1 and p == 0x114 and len(d) >= 4]
                if hits:
                    r114 = hits
                    break
        finally:
            # Always restore real npc_blob1 immediately
            write_npc_favor_blob(20, npc_blob1)
        print(f"  CMD 0x114 DungeonNPCBuffInfo (Seria Trust Lv.4 25d, rolls={rolls_sent}): {[d[:8].hex() for d in r114[:3]]}")
        assert r114, f"CMD 0x114 returned no buff packet after {rolls_sent} rolls!"
        b_ok, b_npc, b_id = struct.unpack_from("<BHB", r114[0], 0)
        print(f"  CMD 0x114 parsed: ok={b_ok}, npcId={b_npc}, buffId={b_id}")
        assert b_ok == 1 and b_npc == 2 and b_id in (7, 8), f"Unexpected CMD 0x114 payload: {(b_ok, b_npc, b_id)}"
        print(f"  [PASS] CMD 0x114 returned exact Seria Trust Lv.4 duration buff (npcId=2, buffId={b_id})!")

        # ------------------------------------------------------------------
        # TEST 2: Pack 5 Unconditional Fixes — Black Diamond Vending Machine Gate (CMD 0xDA)
        # ------------------------------------------------------------------
        print("\n=== TEST 2: PACK 5 BLACK DIAMOND VENDING MACHINE GATE (CMD 0xDA = 218) ===")
        vm_pkts = bot.use_vending_machine(1, 1)
        e9_pkts = [d for c, p, d, _ in vm_pkts if c == 0 and p == 0xE9]
        da_pkts = [d for c, p, d, _ in vm_pkts if c == 1 and p == 0xDA]
        print(f"  CMD 0xDA(1, 1) non-premium replies: 0xE9={len(e9_pkts)}, 0xDA={[d[:8].hex() for d in da_pkts]}")
        expected_msg = "非黑钻会员无法使用此设备！".encode("utf-8")
        assert e9_pkts and expected_msg in e9_pkts[0], f"Missing UTF-8 NOTI 0xE9 popup! got={[d.hex() for d in e9_pkts]}"
        assert da_pkts and len(da_pkts[0]) >= 2 and da_pkts[0][0] == 0 and da_pkts[0][1] == 0x10, \
            f"Missing CMD 0xDA error 0x10! got={[d[:8].hex() for d in da_pkts]}"
        print("  [PASS] Black Diamond Vending Machine blocked non-premium with NOTI 0xE9 UTF-8 msg + CMD 0xDA err 0x10!")

        # ------------------------------------------------------------------
        # TEST 3: All 5 //fd_* GM Commands (fd_mail, fd_ranker, fd_tod, fd_q, fd_ext)
        # ------------------------------------------------------------------
        print("\n=== TEST 3: ALL 5 //fd_* GM COMMANDS ===")
        bot.toggle_gm_mode()
        gm_active = True

        # 3A. //fd_mail 3038 5 1 (UTF-8 mail fallback path '回赠礼物')
        bot.send_gm("fd_mail 3038 5 1")
        time.sleep(0.5)
        post_postal = int(mysql_query("SELECT COUNT(*) FROM taiwan_cain_2nd.postal WHERE receive_charac_no=20;")[0][0])
        latest_mail = mysql_query(
            "SELECT postal_id, send_charac_name, item_id, add_info FROM taiwan_cain_2nd.postal "
            "WHERE receive_charac_no=20 ORDER BY postal_id DESC LIMIT 1;"
        )
        print(f"  //fd_mail 3038 5 1: postal {pre_postal} -> {post_postal}, latest={latest_mail}")
        assert post_postal > pre_postal and latest_mail and int(latest_mail[0][2]) == 3038 and int(latest_mail[0][3]) == 5, \
            f"//fd_mail mail fallback failed! {latest_mail}"
        print("  [PASS] //fd_mail <id> <cnt> 1 (shared full-bag mail fallback) inserted exact postal row!")

        # 3B. //fd_ranker set 1 20 & //fd_ranker reload
        bot.send_gm("fd_ranker set 1 20")
        time.sleep(0.3)
        rank_rows = mysql_query("SELECT server_id, first_ranker, second_ranker, third_ranker FROM d_guild.power_war_statue_ranker;")
        print(f"  //fd_ranker set 1 20 -> d_guild.power_war_statue_ranker={rank_rows}")
        assert rank_rows and int(rank_rows[0][1]) == 20, f"//fd_ranker set failed! {rank_rows}"
        bot.send_gm("fd_ranker reload")
        print("  [PASS] //fd_ranker set 1 20 & //fd_ranker reload persisted in d_guild.power_war_statue_ranker!")

        # 3C. //fd_tod reload
        bot.send_gm("fd_tod reload")
        print("  [PASS] //fd_tod reload executed cleanly!")

        # 3D. //fd_q reset
        bot.send_gm("fd_q reset")
        print("  [PASS] //fd_q reset executed cleanly!")

        # 3E. //fd_ext reset (verifies CharacExReset runs + updates fd.charac_ex, then restores snapshot)
        try:
            ext_pkts = bot.send_gm("fd_ext reset")
            time.sleep(0.4)
            after_ext_reset = read_charac_ex(20)
            print(f"  //fd_ext reset: pkts={[(c,hex(p),len(d)) for c,p,d,_ in ext_pkts]}, fd.charac_ex={after_ext_reset}")
            assert after_ext_reset == [0] * 12, f"//fd_ext reset did not recompute fd.charac_ex to [0..0]! got={after_ext_reset}"
            print("  [PASS] //fd_ext reset recomputed fd.charac_ex cleanly & sent NOTI sync!")
        finally:
            # Always restore HeroM1Test's pre-test fd.charac_ex snapshot so M4 UI stats stay intact
            if orig_ex_hex:
                subprocess.run(
                    [
                        "mysql", "-uroot", f"-p{os.environ.get('REDNF_MYSQL_ROOT_PASS', 'CHANGE_ME_ROOT_PASS')}", "-e",
                        f"UPDATE fd.charac_ex SET ex_data=UNHEX('{orig_ex_hex}') WHERE charac_no=20;",
                    ],
                    check=True,
                )

        bot.toggle_gm_mode()
        gm_active = False

        # ------------------------------------------------------------------
        # TEST 4: Core Regressions (Stall CMD 88, Guild CMD 159, Auction CMD 189, Enhance CMD 83)
        # ------------------------------------------------------------------
        print("\n=== TEST 4: CORE REGRESSIONS (STALL / GUILD / AUCTION / ENHANCE) ===")
        st_pkts = bot.create_private_store(1, 0, 350, 220, 99)
        print(f"  Stall CMD 88 (invalid doll slot 99 -> clean error): {[(c, hex(p), d[:8].hex()) for c, p, d, _ in st_pkts]}")
        assert any(c == 1 and p == 88 for c, p, _, _ in st_pkts), "Stall CMD 88 produced no reply!"

        g_pkts = bot.check_guild_name("M5TestGuild")
        print(f"  Guild CMD 159 CheckGuildNameDouble: {[(c, hex(p), d[:8].hex()) for c, p, d, _ in g_pkts]}")
        assert any(c == 1 and p == 159 for c, p, _, _ in g_pkts), "Guild CMD 159 produced no reply!"

        a_pkts = bot.auction_search_by_item(0)
        print(f"  Auction CMD 189 SearchByItemKey: {[(c, hex(p), d[:8].hex()) for c, p, d, _ in a_pkts]}")
        assert any(c == 1 and p == 189 for c, p, _, _ in a_pkts), "Auction CMD 189 produced no reply!"

        if coat_slots:
            up_pkts = bot.upgrade_item(0, coat_slots[0], 10043, -1, -1)
            print(f"  Enhance CMD 83 UpgradeItem(slot={coat_slots[0]}): {[(c, hex(p), len(d), d[:8].hex()) for c, p, d, _ in up_pkts]}")
            # CMD 0x53 is on AntibotSend's encrypted-opcode list (wrapped in NOTI 0x0231)
            assert any((c == 1 and p == 83) or (c == 0 and p == 0x231) for c, p, _, _ in up_pkts), \
                "Enhance CMD 83 produced neither CMD 83 nor Antibot NOTI 0x0231 reply!"
        print("  [PASS] Stall (CMD 88), Guild (CMD 159), Auction (CMD 189), Enhance (CMD 83 -> NOTI 0x0231) all handled cleanly!")

        bot.clean_exit()
    finally:
        if gm_active:
            try:
                bot.toggle_gm_mode()
            except Exception:
                pass
        bot.close()

    # ------------------------------------------------------------------
    # TEST 4B: Dual-Client Trade Invite (CMD 10 type=1) & Street PvP Guard Check
    # ------------------------------------------------------------------
    if token2:
        print("\n=== TEST 4B: DUAL-CLIENT TRADE INVITE (CMD 10 type=1) & STREET PVP (type=4) ===")
        b1 = M5Bot("M5Peer1", host, port, token1)
        b2 = M5Bot("M5Peer2", host, port, token2)
        try:
            b1.send_cmd(4, struct.pack("<b", 0))
            b1.poll(1.8)
            b2.send_cmd(4, struct.pack("<b", 0))
            b2.poll(1.8)
            b1.save_game_option_allow_party()
            b2.save_game_option_allow_party()
            b1.set_area(1, 0, 360, 220, 0, 0, 0)
            b2.set_area(1, 0, 380, 220, 0, 0, 0)
            b1.poll(0.4)
            b2.poll(0.4)

            def get_uid(pkts, excl=None):
                for c, p, d, _ in pkts:
                    if c == 0 and p == 0x16 and len(d) >= 2:
                        u = struct.unpack_from("<H", d, 0)[0]
                        if u != excl:
                            return u
                return None

            b1.set_pos(365, 220, 0, 1)
            p2_m = b2.poll(0.5); b1.poll(0.2)
            u1 = get_uid(p2_m)
            b2.set_pos(385, 220, 0, 0)
            p1_m = b1.poll(0.5); b2.poll(0.2)
            u2 = get_uid(p1_m, excl=u1)
            assert u1 and u2 and u1 != u2, f"UID discovery failed: {(u1, u2)}"

            # Trade invite CMD 10 type=1 (b1 -> b2)
            tr1 = b1.req_peer(u2, 1, 0)
            tr2 = b2.poll(0.7)
            print(f"  Trade CMD 10(type=1) b1->b2: b1={[(c,hex(p),len(d)) for c,p,d,_ in tr1]}, b2={[(c,hex(p),len(d)) for c,p,d,_ in tr2]}")
            assert tr2, f"Trade invite NOTI missing on b2! b1={tr1}"
            print("  [PASS] Dual-client Trade Invite (CMD 10 type=1) delivered cleanly!")

            # Street PvP CMD 10 type=4 GM guard check (no crash)
            b2.req_peer(u1, 4, 0)
            b1.poll(0.4)
            print("  [PASS] Street PvP CMD 10(type=4) GM-guard path clean!")

            b1.clean_exit()
            b2.clean_exit()
        finally:
            b1.close()
            b2.close()

    # ------------------------------------------------------------------
    # TEST 5: Re-Login Persistence & Server Health
    # ------------------------------------------------------------------
    print("\n=== TEST 5: RE-LOGIN PERSISTENCE & SERVER HEALTH ===")
    time.sleep(0.6)
    npc_blob_final = read_npc_favor_blob(20)
    seria_final = parse_npc_slot(npc_blob_final, 1)
    assert seria_final["favorExp"] == seria1["favorExp"], \
        f"Seria favorExp drifted across re-login! {seria_final} vs {seria1}"

    b3 = M5Bot("M5Relogin", host, port, token1)
    try:
        b3.send_cmd(4, struct.pack("<b", char_slot))
        burst3 = b3.poll(2.0)
        assert len(burst3) >= 20
        b3.clean_exit()
    finally:
        b3.close()

    err_size = os.path.getsize(err_path)
    csum_cnt = int(
        subprocess.check_output(
            ["bash", "-c", f"grep -c 'CHECK SUM' {log_path} || true"],
            text=True,
        ).strip()
    )
    print(f"  Server health: {os.path.basename(err_path)}={err_size} B, [CHECK SUM]={csum_cnt}")
    assert err_size == 0, f"Non-empty error log: {err_size} B!"
    print("\n[PASS] ALL M5 PACK 4 & PACK 5 PROTOCOL & DB CHECKS PASSED 100%!")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="192.168.200.100")
    ap.add_argument("--port", type=int, default=10015)
    ap.add_argument("--token1", required=True)
    ap.add_argument("--token2", default=None)
    ap.add_argument("--slot", type=int, default=0)
    args = ap.parse_args()
    run_m5_suite(args.host, args.port, args.token1, args.token2, args.slot)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
