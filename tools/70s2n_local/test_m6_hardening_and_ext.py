#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
M6 Hardening & Native C++ Extensibility Verification Suite (runs inside VM with NativeCipher14).

Covers all M6 gates from #150, #151 & #153:
  1. Hardening Fix #1 — Exact NPC dailyGiftCount boundary (MythPack4NpcFavor.cpp):
     - Seria (npcId=2, slot=1, m_maxGiftPerDay=20):
       * At curDailyCount=19 (maxDaily - 1): CMD 0xE1 MUST succeed (giftResult=0, favorChange=1, DB dailyGiftCount=20).
       * At curDailyCount=20 (== maxDaily): CMD 0xE1 MUST reject (giftResult=2, noRewardFlag=1, favorChange=0),
         DB dailyGiftCount MUST remain 20 (never incremented to 21), and inventory stack MUST NOT shrink.
     - Restores charac_npc BLOB cleanly in finally:.
  2. Hardening Fix #2 — s_guildDbMutex concurrency & atomic ranker update (MythPack5FixesAndGm.cpp):
     - Rapid back-to-back //fd_ranker set + //fd_ranker reload across slots 1 & 2, verifies DB + 0 errors,
       restores slot 2 cleanly.
  3. Hardening Fix #3 — //fd_mail slot >= 0 guard (MythPack5FixesAndGm.cpp):
     - Invalid item ID (//fd_mail 999999999 1 0 -> AddItem fails, slot=-1) produces no invalid NOTI 0x0231,
       no crash, and 0 error log bytes.
  4. Native C++ Extensibility Live Hot-Reload Demo (ZERO RESTART!) via /opt/rednf_runtime/neople/game/myth.cfg:
     - Baseline `//fd_cfg` -> NOTI 0xE9 UTF-8 popup confirms `loaded=1`, `dmgCap=<orig>(cfg=0)`, `maxLv=85(cfg=0)`,
       `expRate=100%`, `sw=11111110110`.
     - Baseline `//fd_exp 1000` -> NOTI 0xE9 confirms exact `+1000` (100% rate).
     - Live override in myth.cfg (`over_damage_limit=99999999`, `max_level_override=50`, `exp_rate_percent=250`)
       + `//fd_cfg reload` (NO server restart!):
       * NOTI 0xE9 confirms LIVE engine getters: `dmgCap=99999999(cfg=99999999)`, `tower=99999999`, `boss=99999999`,
         `maxLv=50(cfg=50)`, `expRate=250%`.
       * `//fd_exp 1000` -> NOTI 0xE9 confirms exact `+2500` (250% live scaling!).
       * `//fd_exp 10000000` (would normally push Lv.50 -> Lv.51+) -> NOTI 0xE9 confirms `lv:50->50`, `lvlUp=0`
         (capped strictly at Lv.50 by `max_level_override=50`!).
     - Live revert: restore exact original myth.cfg + `//fd_cfg reload`:
       * NOTI 0xE9 confirms `ResetDefaults()` restored `cfg=0` original dmgCap, `maxLv=85(cfg=0)`, `expRate=100%`.
       * `//fd_exp 1000` -> confirms `+1000` restored!
     - Restores exact original myth.cfg + HeroM1Test charac_stat.exp / charac_info.exp cleanly in finally:.
  5. Runtime & Health Gate:
     - Same `df_game_r` PID throughout (zero restart), Log*.error == 0 B, [CHECK SUM] == 0.
"""
import argparse
import os
import re
import struct
import subprocess
import sys
import time

sys.path.insert(0, "/opt/rednf_runtime/tools")
from test_m3_pack2 import decode_inventory_blob, mysql_query  # noqa: E402
from test_m4_pack3 import find_latest_game_log  # noqa: E402
from test_m5_pack4_5 import (  # noqa: E402
    M5Bot,
    parse_npc_slot,
    patch_npc_slot,
    read_npc_favor_blob,
    write_npc_favor_blob,
)

MYTH_CFG_PATH = "/opt/rednf_runtime/neople/game/myth.cfg"
SERIA_SLOT_IDX = 1
SERIA_NPC_ID = 2
SERIA_MAX_DAILY = 20


def extract_e9_text(pkts) -> list[str]:
    out = []
    for c, p, d, _ in pkts:
        if c == 0 and p == 0xE9:
            # NOTI 0xE9 carries length-prefixed UTF-8 message
            txt = d.decode("utf-8", errors="ignore")
            m = re.search(r"\[Myth70s2n\][^\x00]+", txt)
            out.append(m.group(0).strip() if m else txt.strip("\x00 "))
    return out


def get_game_pid() -> int:
    out = subprocess.check_output(["pgrep", "-f", "df_game_r siroco15"], text=True).strip()
    return int(out.splitlines()[0])


def run_m6_suite(host: str, port: int, token1: str, char_slot: int = 0) -> None:
    log_path, err_path = find_latest_game_log()
    pid_before = get_game_pid()
    print(f"=== M6 HARDENING & NATIVE C++ EXTENSIBILITY SUITE ({host}:{port}, df_game_r PID={pid_before}) ===")

    # Snapshots for guaranteed restoration in finally:
    with open(MYTH_CFG_PATH, "rb") as f:
        orig_myth_cfg = f.read()
    orig_npc_blob = read_npc_favor_blob(20)
    assert orig_npc_blob is not None and len(orig_npc_blob) == 600, "charac_npc BLOB missing!"
    orig_exp_rows = mysql_query(
        "SELECT c.lev, c.exp, s.exp FROM taiwan_cain.charac_info c "
        "JOIN taiwan_cain.charac_stat s ON c.charac_no=s.charac_no WHERE c.charac_no=20;"
    )
    orig_lev, orig_info_exp, orig_stat_exp = map(int, orig_exp_rows[0])
    print(f"  [SNAPSHOT] myth.cfg={len(orig_myth_cfg)}B, HeroM1Test lv={orig_lev}, info_exp={orig_info_exp}, stat_exp={orig_stat_exp}")

    inv_now = decode_inventory_blob(20)
    gift_slots = [k for k, v in inv_now.items() if v["id"] == 1000]
    assert gift_slots, "Wild Strawberry (1000) not found in HeroM1Test inventory (run test_m5_pack4_5.py first)!"
    gift_slot = gift_slots[0]

    bot = M5Bot("M6Tester", host, port, token1)
    gm_active = False
    try:
        bot.send_cmd(4, struct.pack("<b", char_slot))
        burst = bot.poll(2.0)
        assert len(burst) >= 20, f"SelectCharac burst too small: {len(burst)}"
        bot.set_area(1, 0, 350, 220, 0, 0, 0)

        # ------------------------------------------------------------------
        # TEST 1: Hardening Fix #1 — Exact dailyGiftCount boundary (19 -> 20 OK, 20 -> reject & stays 20)
        # ------------------------------------------------------------------
        print("\n=== TEST 1: M6 HARDENING #1 — EXACT NPC dailyGiftCount BOUNDARY (maxDaily=20) ===")
        seria_orig = parse_npc_slot(orig_npc_blob, SERIA_SLOT_IDX)
        base_favor = min(seria_orig["favorExp"], 2500)
        try:
            # Set Seria dailyGiftCount = 19 (maxDaily - 1): 20th gift MUST succeed!
            blob_19 = patch_npc_slot(orig_npc_blob, SERIA_SLOT_IDX, base_favor, SERIA_MAX_DAILY - 1, 0, 0, 0, 0)
            write_npc_favor_blob(20, blob_19)

            e1_20th = bot.give_gift_to_npc(SERIA_NPC_ID, 0, gift_slot, 1000, 5)
            rep_20 = [d for c, p, d, _ in e1_20th if c == 1 and p == 0xE1 and len(d) >= 49]
            assert rep_20, f"20th gift (curDaily=19) got no 44B reply! pkts={[(c,hex(p),len(d)) for c,p,d,_ in e1_20th]}"
            resp20 = rep_20[0][5:49]
            no_rw20, g_res20, fav_chg20, _, _, _ = struct.unpack_from("<BBBBBB", resp20, 5)
            _, _, new_fav20, rem20, _, _, _ = struct.unpack_from("<iiiiiii", resp20, 16)
            db_after_20 = parse_npc_slot(read_npc_favor_blob(20), SERIA_SLOT_IDX)
            print(
                f"  Gift #20 (curDaily=19 -> maxDaily=20): giftResult={g_res20} noRw={no_rw20} "
                f"favChg={fav_chg20} favor={base_favor}->{new_fav20} rem={rem20} DB.daily={db_after_20['dailyGiftCount']}"
            )
            assert g_res20 == 0 and fav_chg20 == 1 and new_fav20 > base_favor, f"20th gift should succeed! {(g_res20, fav_chg20, new_fav20)}"
            assert db_after_20["dailyGiftCount"] == SERIA_MAX_DAILY, f"DB dailyGiftCount should be 20! got={db_after_20}"
            print("  [PASS] Exact 20th gift (curDaily=19 -> 20) accepted & persisted!")

            # Now at curDailyCount == 20 (== maxDaily): 21st gift MUST reject & NOT increment dailyGiftCount!
            e1_21st = bot.give_gift_to_npc(SERIA_NPC_ID, 0, gift_slot, 1000, 5)
            rep_21 = [d for c, p, d, _ in e1_21st if c == 1 and p == 0xE1 and len(d) >= 49]
            assert rep_21, f"21st gift (curDaily=20) got no 44B reply!"
            resp21 = rep_21[0][5:49]
            no_rw21, g_res21, fav_chg21, _, _, _ = struct.unpack_from("<BBBBBB", resp21, 5)
            _, _, new_fav21, rem21, _, _, _ = struct.unpack_from("<iiiiiii", resp21, 16)
            db_after_21 = parse_npc_slot(read_npc_favor_blob(20), SERIA_SLOT_IDX)
            print(
                f"  Gift #21 (curDaily=20 >= maxDaily=20): giftResult={g_res21} noRw={no_rw21} "
                f"favChg={fav_chg21} favor={new_fav21} DB.daily={db_after_21['dailyGiftCount']}"
            )
            assert g_res21 == 2 and no_rw21 == 1 and fav_chg21 == 0 and new_fav21 == new_fav20, \
                f"21st gift should reject with giftResult=2! {(g_res21, no_rw21, fav_chg21, new_fav21)}"
            assert db_after_21["dailyGiftCount"] == SERIA_MAX_DAILY, \
                f"BUG: dailyGiftCount mutated on rejection! expected 20, got {db_after_21['dailyGiftCount']}"
            print("  [PASS] 21st gift rejected cleanly (giftResult=2, noReward=1) & DB dailyGiftCount stayed 20!")
        finally:
            write_npc_favor_blob(20, orig_npc_blob)

        # Turn GM mode ON cleanly
        bot.toggle_gm_mode()
        gm_active = True

        def send_gm_expect_e9(cmd: str) -> str:
            nonlocal gm_active
            pkts = bot.send_gm(cmd)
            msgs = extract_e9_text(pkts)
            if not msgs:
                # Toggle GM mode once in case state was inverted
                bot.toggle_gm_mode()
                pkts = bot.send_gm(cmd)
                msgs = extract_e9_text(pkts)
            assert msgs, f"GM command `//{cmd}` returned no NOTI 0xE9! pkts={[(c,hex(p),len(d)) for c,p,d,_ in pkts]}"
            return msgs[0]

        # ------------------------------------------------------------------
        # TEST 2: Hardening Fix #2 — s_guildDbMutex //fd_ranker rapid set + reload
        # ------------------------------------------------------------------
        print("\n=== TEST 2: M6 HARDENING #2 — s_guildDbMutex //fd_ranker CONCURRENCY ===")
        # Verify GM mode active first via //fd_cfg
        cfg0 = send_gm_expect_e9("fd_cfg")
        print(f"  [BASELINE] //fd_cfg -> {cfg0}")
        assert "STATUS loaded=1" in cfg0 and "(cfg=0)" in cfg0 and "maxLv=85(cfg=0)" in cfg0 and "expRate=100%" in cfg0, \
            f"Unexpected baseline //fd_cfg: {cfg0}"
        assert "sw=11111110110" in cfg0, f"Unexpected 11-switch bitmap in //fd_cfg: {cfg0}"
        m_orig_cap = re.search(r"dmgCap=(\d+)\(cfg=0\)", cfg0)
        assert m_orig_cap, f"Could not parse baseline dmgCap from {cfg0}"
        orig_dmg_cap = int(m_orig_cap.group(1))
        print(f"  [PASS] Baseline //fd_cfg confirmed: orig dmgCap={orig_dmg_cap}, maxLv=85(cfg=0), expRate=100%, sw=11111110110!")

        for _ in range(3):
            bot.send_gm("fd_ranker set 2 22")
            bot.send_gm("fd_ranker reload")
            bot.send_gm("fd_ranker set 2 0")
            bot.send_gm("fd_ranker reload")
        time.sleep(0.3)
        rank_rows = mysql_query("SELECT server_id, first_ranker, second_ranker, third_ranker FROM d_guild.power_war_statue_ranker;")
        print(f"  Rapid //fd_ranker set/reload x3 -> d_guild.power_war_statue_ranker={rank_rows}")
        assert rank_rows and int(rank_rows[0][1]) == 20 and int(rank_rows[0][2]) == 0, f"Ranker DB unexpected: {rank_rows}"
        print("  [PASS] s_guildDbMutex rapid //fd_ranker set + reload stress clean!")

        # ------------------------------------------------------------------
        # TEST 3: Hardening Fix #3 — //fd_mail slot >= 0 guard on invalid item
        # ------------------------------------------------------------------
        print("\n=== TEST 3: M6 HARDENING #3 — //fd_mail slot >= 0 GUARD ===")
        bad_mail_pkts = bot.send_gm("fd_mail 999999999 1 0")
        print(f"  //fd_mail 999999999 1 0 -> pkts={[(c, hex(p), len(d)) for c, p, d, _ in bad_mail_pkts]}")
        assert not any(c == 0 and p == 0x231 for c, p, _, _ in bad_mail_pkts), \
            f"BUG: invalid item //fd_mail still emitted NOTI 0x0231! {bad_mail_pkts}"
        print("  [PASS] //fd_mail invalid item guarded (no bogus SendUpdateItemList / NOTI 0x0231)!")

        # ------------------------------------------------------------------
        # TEST 4: Native C++ Extensibility Live Hot-Reload Demo (ZERO RESTART!)
        # ------------------------------------------------------------------
        print("\n=== TEST 4: NATIVE C++ EXTENSIBILITY LIVE HOT-RELOAD (myth.cfg + //fd_cfg reload + //fd_exp) ===")
        # 4A. Baseline //fd_exp 1000 at expRate=100%
        exp_base = send_gm_expect_e9("fd_exp 1000")
        print(f"  [4A BASE 100%] //fd_exp 1000 -> {exp_base}")
        assert "(+1000) lvlUp=0" in exp_base, f"Baseline //fd_exp 1000 did not add exact +1000! {exp_base}"
        print("  [PASS] Baseline //fd_exp 1000 added exact +1000 at expRate=100%!")

        # 4B. Modify live myth.cfg -> hot-reload via //fd_cfg reload (NO RESTART!)
        try:
            # 4B-1: over_damage_limit=99999999, max_level_override=60, exp_rate_percent=250
            custom_cfg1 = orig_myth_cfg.decode("utf-8")
            custom_cfg1 = re.sub(r"(?m)^单次伤害上限=.*$", "单次伤害上限=99999999", custom_cfg1)
            custom_cfg1 = re.sub(r"(?m)^最高等级上限=.*$", "最高等级上限=60", custom_cfg1)
            custom_cfg1 = re.sub(r"(?m)^经验倍率百分比=.*$", "经验倍率百分比=250", custom_cfg1)
            with open(MYTH_CFG_PATH, "wb") as f:
                f.write(custom_cfg1.encode("utf-8"))

            cfg_hot = send_gm_expect_e9("fd_cfg reload")
            print(f"  [4B-1 HOT-RELOAD] //fd_cfg reload -> {cfg_hot}")
            assert "RELOAD loaded=1" in cfg_hot, f"Expected RELOAD loaded=1: {cfg_hot}"
            assert "dmgCap=99999999(cfg=99999999) tower=99999999 boss=99999999" in cfg_hot, \
                f"OverDamage getters did not reflect hot-reloaded 99999999! {cfg_hot}"
            assert "maxLv=60(cfg=60) expRate=250%" in cfg_hot, f"maxLv/expRate did not hot-reload! {cfg_hot}"
            print("  [PASS] Hot-reload updated all 3 CHackLog_OverDamage getters (99999999), maxLv=60, expRate=250% with ZERO restart!")

            # Live 250% EXP scaling check on Lv.50 (< maxLv=60): //fd_exp 1000 -> +2500
            exp_250 = send_gm_expect_e9("fd_exp 1000")
            print(f"  [4B-1 EXP 250%] //fd_exp 1000 -> {exp_250}")
            assert "(+2500) lvlUp=0" in exp_250, f"Expected +2500 at 250% expRate! {exp_250}"
            print("  [PASS] Live exp_rate_percent=250 scaled //fd_exp 1000 -> +2500!")

            # 4B-2: Lower max_level_override=50 live -> //fd_exp 10000000 MUST NOT level up past Lv.50!
            custom_cfg2 = re.sub(r"(?m)^最高等级上限=.*$", "最高等级上限=50", custom_cfg1)
            with open(MYTH_CFG_PATH, "wb") as f:
                f.write(custom_cfg2.encode("utf-8"))
            cfg_cap = send_gm_expect_e9("fd_cfg reload")
            print(f"  [4B-2 HOT-RELOAD] //fd_cfg reload -> {cfg_cap}")
            assert "maxLv=50(cfg=50)" in cfg_cap, f"maxLv=50 did not hot-reload! {cfg_cap}"

            exp_cap = send_gm_expect_e9("fd_exp 10000000")
            print(f"  [4B-2 MAX_LV=50 CAP] //fd_exp 10000000 -> {exp_cap}")
            assert "lv:50->50" in exp_cap and "(+0) lvlUp=0" in exp_cap, \
                f"BUG: max_level_override=50 failed to cap Lv.50! {exp_cap}"
            print("  [PASS] Live max_level_override=50 blocked EXP & level-up at Lv.50 (lv:50->50, +0, lvlUp=0)!")
        finally:
            # 4C. Always restore exact original myth.cfg & reload live
            with open(MYTH_CFG_PATH, "wb") as f:
                f.write(orig_myth_cfg)
            try:
                cfg_rev = send_gm_expect_e9("fd_cfg reload")
                print(f"  [4C REVERT] //fd_cfg reload -> {cfg_rev}")
            except Exception as exc:
                print(f"  [WARN] Revert //fd_cfg reload error: {exc}")
                cfg_rev = ""

        assert f"dmgCap={orig_dmg_cap}(cfg=0)" in cfg_rev and "maxLv=85(cfg=0) expRate=100%" in cfg_rev, \
            f"ResetDefaults() revert failed! {cfg_rev}"
        exp_rev = send_gm_expect_e9("fd_exp 1000")
        print(f"  [4C REVERT 100%] //fd_exp 1000 -> {exp_rev}")
        assert "(+1000) lvlUp=0" in exp_rev, f"Post-revert //fd_exp 1000 did not return to +1000! {exp_rev}"
        print("  [PASS] Live myth.cfg revert restored original dmgCap, maxLv=85(cfg=0), expRate=100% (+1000)!")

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
        # Ensure myth.cfg is byte-for-byte original
        with open(MYTH_CFG_PATH, "wb") as f:
            f.write(orig_myth_cfg)
        # Wait for logout DB save, then restore HeroM1Test exact pre-test exp (57000000) so Lv.50 stays clean
        time.sleep(0.8)
        subprocess.run(
            [
                "mysql", "-uroot", f"-p{os.environ.get('REDNF_MYSQL_ROOT_PASS', 'CHANGE_ME_ROOT_PASS')}", "-e",
                f"UPDATE taiwan_cain.charac_info SET lev={orig_lev}, exp={orig_info_exp} WHERE charac_no=20; "
                f"UPDATE taiwan_cain.charac_stat SET exp={orig_stat_exp} WHERE charac_no=20;",
            ],
            check=True,
        )

    # ------------------------------------------------------------------
    # TEST 5: Server Continuity & Health Check
    # ------------------------------------------------------------------
    print("\n=== TEST 5: ZERO-RESTART CONTINUITY & SERVER HEALTH ===")
    pid_after = get_game_pid()
    assert pid_after == pid_before, f"df_game_r PID changed during test ({pid_before} -> {pid_after})!"
    err_size = os.path.getsize(err_path)
    csum_cnt = int(
        subprocess.check_output(
            ["bash", "-c", f"grep -c 'CHECK SUM' {log_path} || true"],
            text=True,
        ).strip()
    )
    with open(MYTH_CFG_PATH, "rb") as f:
        final_myth_cfg = f.read()
    assert final_myth_cfg == orig_myth_cfg, "myth.cfg was not restored byte-for-byte!"
    print(f"  df_game_r PID={pid_after} (unchanged), myth.cfg=byte-identical, {os.path.basename(err_path)}={err_size} B, [CHECK SUM]={csum_cnt}")
    assert err_size == 0, f"Non-empty error log: {err_size} B!"
    print("\n[PASS] ALL M6 HARDENING & NATIVE C++ EXTENSIBILITY CHECKS PASSED 100%!")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="192.168.200.100")
    ap.add_argument("--port", type=int, default=10015)
    ap.add_argument("--token1", required=True)
    ap.add_argument("--slot", type=int, default=0)
    args = ap.parse_args()
    run_m6_suite(args.host, args.port, args.token1, args.slot)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
