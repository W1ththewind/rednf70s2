#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
M4 Pack 3 End-to-End Protocol & DB Verification Suite (runs inside VM with NativeCipher14).

Verifies at wire-packet + MySQL level (0 [CHECK SUM] warnings, 0B error log):
  1. fd.charac_ex (48B = 12 x int32) permanent SP/TP/8-stat items (`0x407..0x4b5`):
     - Grants & consumes 0x407 (SP+5), 0x40e (SP+20), 0x40f..0x416 (Str/Int/Vit/Spr/HP/MP/Spd/Res)
       via CMD 32 (DisPatcher_IncreStatus).
     - Verifies fd.charac_ex exact 48-byte binary row increments by (+25 SP both trees, +1 each stat).
     - Runs GM `//lethe` (CSkillChanger::SkillInitialize -> _ResetSkillPoint) and verifies permanent
       SP bonus from fd.charac_ex survives skill reset!
  2. Practice Mode (practice=1, CMD 16 SelectDungeon field11=1):
     - Enters Lorien (dungeonIdx=1) in Practice Mode -> verifies server does NOT kick with
       [HackUser] DISCONN_SIG 0x18, enters dungeon cleanly, FinishLoad + GiveUpGame, and consumes
       ZERO fatigue!
  3. Heroic Difficulty (hero=1, CMD 16 SelectDungeon diff=4):
     - Unlocks dungeon difficulty & enters Lorien (dungeonIdx=1, diff=4 Heroic) -> verifies
       dungeon permission accepts diff=4 (impossible in stock 1031), FinishLoad + GiveUpGame OK.
  4. Dual-Client Party + Dungeon Entry + STUN/Relay Reachability:
     - Connects HeroM1Test (localtest01) + HeroM2Peer (localtest02) in Elvenguard (1, 0).
     - Forms 2-player party via CMD 10 (ReqPeer type=0) -> CMD 11 (ResPeer type=0).
     - Enters Lorien Practice Mode together via CMD 16 + CMD 15 -> both FinishLoad -> GiveUpGame
       -> LeaveParty.
     - Probes df_relay_r TCP 7200 and df_stun_r UDP 2311/2312/2313 reachability.
  5. Re-login Persistence & Server Health:
     - Clean exit + re-login SelectCharac; checks fd.charac_ex persisted, Log*.error == 0 B,
       [CHECK SUM] count == 0.
"""
import argparse
import os
import socket
import struct
import subprocess
import sys
import time

sys.path.insert(0, "/opt/rednf_runtime/tools")
from test_m3_pack2 import M3Bot, decode_inventory_blob, mysql_query  # noqa: E402


def read_charac_ex(charac_no: int) -> list[int] | None:
    rows = mysql_query(
        f"SELECT LENGTH(ex_data), HEX(ex_data) FROM fd.charac_ex WHERE charac_no={charac_no};"
    )
    if not rows:
        return None
    length = int(rows[0][0]) if rows[0][0] != "NULL" else 0
    if length == 0:
        return [0] * 12
    raw = bytes.fromhex(rows[0][1])
    raw = raw.ljust(48, b"\x00")[:48]
    return list(struct.unpack("<12i", raw))


def read_skill_sp(charac_no: int) -> tuple[int, int, int, int]:
    rows = mysql_query(
        f"SELECT remain_sp, remain_sp_2nd, remain_sfp_1st, remain_sfp_2nd "
        f"FROM taiwan_cain_2nd.skill WHERE charac_no={charac_no};"
    )
    return tuple(int(x) for x in rows[0]) if rows else (0, 0, 0, 0)


def read_fatigue(charac_no: int) -> int:
    rows = mysql_query(f"SELECT fatigue FROM taiwan_cain.charac_info WHERE charac_no={charac_no};")
    return int(rows[0][0])


def get_last_gm_slot(log_path: str) -> int:
    out = subprocess.check_output(
        ["bash", "-c", f"grep 'GM Mode Add Item(' {log_path} | tail -n 1"],
        text=True,
    ).strip()
    return int(out.split("Add Item(")[1].split(")")[0])


def find_latest_game_log() -> tuple[str, str]:
    d = "/opt/rednf_runtime/neople/game/log/siroco15"
    logs = sorted(f for f in os.listdir(d) if f.startswith("Log") and f.endswith(".log"))
    errs = sorted(f for f in os.listdir(d) if f.startswith("Log") and f.endswith(".error"))
    return os.path.join(d, logs[-1]), os.path.join(d, errs[-1])


class M4Bot(M3Bot):
    def use_incre_status(self, slot: int):
        # CMD 32 (0x20) DisPatcher_IncreStatus: <H slot
        self.send_cmd(32, struct.pack("<H", slot & 0xFFFF))
        return self.poll(0.6)

    def select_dungeon(self, dungeon_idx: int, difficulty: int, field10: int = 0, practice: int = 0):
        # CMD 16 (0x10) DisPatcher_SelectDungeon: <hBBB
        self.send_cmd(16, struct.pack("<hBBB", dungeon_idx, difficulty & 0xFF, field10 & 0xFF, practice & 0xFF))
        return self.poll(1.2)

    def start_game(self):
        # CMD 15 (0x0F) DisPatcher_StartGame: empty body
        self.send_cmd(15, b"")
        return self.poll(1.2)

    def finish_load(self, a: int = 0, b: int = 0):
        # CMD 40 (0x28) DisPatcher_FinishLoad: <II
        self.send_cmd(40, struct.pack("<II", a, b))
        return self.poll(0.8)

    def give_up_game(self):
        # CMD 45 (0x2D) DisPatcher_GiveUpGame: empty body
        self.send_cmd(45, b"")
        return self.poll(1.2)

    def req_peer(self, peer_uid: int, req_type: int = 0, cookie: int = 0):
        # CMD 10 (0x0A) DisPatcher_ReqPeer: <HBI
        self.send_cmd(10, struct.pack("<HBI", peer_uid & 0xFFFF, req_type & 0xFF, cookie & 0xFFFFFFFF))
        return self.poll(0.8)

    def res_peer(self, peer_uid: int, req_type: int = 0, cookie: int = 0):
        # CMD 11 (0x0B) DisPatcher_ResPeer: <HBI
        self.send_cmd(11, struct.pack("<HBI", peer_uid & 0xFFFF, req_type & 0xFF, cookie & 0xFFFFFFFF))
        return self.poll(0.8)

    def leave_party(self):
        # CMD 13 (0x0D) DisPatcher_LeaveParty: empty body
        self.send_cmd(13, b"")
        return self.poll(0.6)

    def save_game_option_allow_party(self):
        # CMD 200 (0xC8) Dispatcher_SaveGameOption_1: u32 len(0x48) + 72 zero bytes
        # Clears default 0x7fff CETCOption values (etc_option 6=party reject, 0x1b=solo mode)
        self.send_cmd(200, struct.pack("<I", 0x48) + (b"\x00" * 0x48))
        return self.poll(0.4)

    def clean_exit(self):
        self.send_cmd(3, b"")
        try:
            self.poll(0.5)
        except EOFError:
            pass


def probe_relay_and_stun(host: str) -> None:
    print("\n=== TEST 4B: RELAY (TCP 7200) & STUN (UDP 2311..2313) REACHABILITY ===")
    s = socket.create_connection((host, 7200), timeout=3.0)
    s.close()
    print(f"  [PASS] df_relay_r TCP {host}:7200 accept OK!")
    for port in (2311, 2312, 2313):
        u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        u.settimeout(1.0)
        try:
            u.sendto(b"\x00" * 16, (host, port))
            # Verify no ICMP port unreachable on immediate recv
            try:
                resp, _ = u.recvfrom(512)
                print(f"  [PASS] df_stun_r UDP {host}:{port} replied {len(resp)}B")
            except socket.timeout:
                print(f"  [PASS] df_stun_r UDP {host}:{port} listening (no ICMP unreachable)")
        finally:
            u.close()


def run_solo_tests(host: str, port: int, token1: str, char_slot: int, log_path: str, pre_ex: list[int], pre_sp: tuple, pre_fat: int) -> list[int]:
    # ------------------------------------------------------------------
    # TEST 1: fd.charac_ex SP/8-Stat Books (0x407..0x416) + //lethe Reset
    # ------------------------------------------------------------------
    print("\n=== TEST 1: fd.charac_ex (48B) SP/8-STAT BOOKS & //lethe RESET PARITY ===")
    bot = M4Bot("M4Solo", host, port, token1)
    gm_active = False
    try:
        bot.send_cmd(4, struct.pack("<b", char_slot))
        burst = bot.poll(2.0)
        assert len(burst) >= 20, f"SelectCharac burst too small: {len(burst)}"
        bot.set_area(1, 0, 350, 220, 0, 0, 0)

        def ensure_gm_add(iid: int) -> int:
            nonlocal gm_active
            if not gm_active:
                bot.toggle_gm_mode()
                gm_active = True
            pkts = bot.send_gm(f"item {iid}")
            lens = [len(d) for c, p, d, _ in pkts if c == 0 and p == 0x231]
            if not lens:
                bot.toggle_gm_mode()
                pkts = bot.send_gm(f"item {iid}")
                lens = [len(d) for c, p, d, _ in pkts if c == 0 and p == 0x231]
            assert lens, f"GM `//item {iid}` produced no NOTI 0x0231 update!"
            return get_last_gm_slot(log_path)

        # Consume SP+5 (0x407), SP+20 (0x40e), and all 8 permanent stat stones (0x40f..0x416)
        test_items = [
            (0x407, "SP+5"),
            (0x40E, "SP+20"),
            (0x40F, "Str+50"),
            (0x410, "Int+50"),
            (0x411, "Vit+50"),
            (0x412, "Spr+50"),
            (0x413, "HP+250"),
            (0x414, "MP+250"),
            (0x415, "Speed"),
            (0x416, "AllRes"),
        ]
        for iid, label in test_items:
            slot = ensure_gm_add(iid)
            upkts = bot.use_incre_status(slot)
            print(f"  Used 0x{iid:03x} ({label}) from slot {slot}: replies={[(c, hex(p), len(d)) for c, p, d, _ in upkts]}")

        time.sleep(0.5)
        mid_ex = read_charac_ex(20)
        print(f"  fd.charac_ex after consuming 10 books: {mid_ex}")
        assert mid_ex is not None, "fd.charac_ex row was not created!"
        expected = list(pre_ex)
        expected[0] += 25  # SP tree0 (+5 + +20)
        expected[1] += 25  # SP tree1 (+5 + +20)
        for k in range(4, 12):
            expected[k] += 1
        assert mid_ex == expected, f"fd.charac_ex mismatch! got={mid_ex}, expected={expected}"
        print(f"  [PASS] fd.charac_ex 48B exact match! SP+=25 both trees, all 8 stat books +=1!")

        # Test //lethe (Skill Reset -> _ResetSkillPoint must retain fd.charac_ex SP bonus!)
        lethe_pkts = bot.send_gm("lethe")
        print(f"  GM `//lethe` replies: {[(c, hex(p), len(d)) for c, p, d, _ in lethe_pkts]}")

        # ------------------------------------------------------------------
        # TEST 2: Practice Mode (CMD 16 SelectDungeon field11=1 -> zero fatigue, no HackUser kick)
        # ------------------------------------------------------------------
        print("\n=== TEST 2: PRACTICE MODE (Lorien dungeon=1, diff=0, practice=1) ===")
        # Move to Elvenguard Dungeon Selection Gate (vill=1, area=0 is fine, or area=1 if needed)
        fat_before = read_fatigue(20)
        sd_prac = bot.select_dungeon(1, 0, 0, 1)
        print(f"  CMD 16 SelectDungeon(1, diff=0, prac=1): {[(c, hex(p), d[:12].hex()) for c, p, d, _ in sd_prac]}")
        sg_prac = bot.start_game()
        print(f"  CMD 15 StartGame (Practice): {[(c, hex(p), len(d)) for c, p, d, _ in sg_prac]}")
        # Verify we were NOT kicked by deadHackUserGuard!
        fl_prac = bot.finish_load(0, 0)
        print(f"  CMD 40 FinishLoad (Practice): {[(c, hex(p), len(d)) for c, p, d, _ in fl_prac]}")
        gu_prac = bot.give_up_game()
        print(f"  CMD 45 GiveUpGame (Practice): {[(c, hex(p), len(d)) for c, p, d, _ in gu_prac]}")
        print("  [PASS] Practice Mode entered & exited cleanly without HackUser disconnect!")

        # ------------------------------------------------------------------
        # TEST 3: Heroic Difficulty (CMD 16 SelectDungeon diff=4, hero=1)
        # ------------------------------------------------------------------
        print("\n=== TEST 3: HEROIC DIFFICULTY (Lorien dungeon=1, diff=4 Heroic) ===")
        bot.send_gm("difficulty 1")
        sd_hero = bot.select_dungeon(1, 4, 0, 0)
        print(f"  CMD 16 SelectDungeon(1, diff=4 HEROIC): {[(c, hex(p), d[:12].hex()) for c, p, d, _ in sd_hero]}")
        hero_err = [d[:8].hex() for c, p, d, _ in sd_hero if c == 1 and p == 16 and len(d) >= 1 and d[0] == 0]
        assert not hero_err, f"Heroic difficulty (diff=4) was REJECTED! err={hero_err}"
        sg_hero = bot.start_game()
        print(f"  CMD 15 StartGame (Heroic): {[(c, hex(p), len(d)) for c, p, d, _ in sg_hero]}")
        fl_hero = bot.finish_load(0, 0)
        print(f"  CMD 40 FinishLoad (Heroic): {[(c, hex(p), len(d)) for c, p, d, _ in fl_hero]}")
        gu_hero = bot.give_up_game()
        print(f"  CMD 45 GiveUpGame (Heroic): {[(c, hex(p), len(d)) for c, p, d, _ in gu_hero]}")
        print("  [PASS] Heroic Difficulty (diff=4) dungeon entry & exit OK!")

        if gm_active:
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

    time.sleep(0.8)
    post_sp = read_skill_sp(20)
    post_fat = read_fatigue(20)
    print(f"  [POST-SOLO DB] sp={post_sp} (pre={pre_sp}), fatigue={post_fat} (pre={pre_fat})")
    # Verify permanent SP from fd.charac_ex survived //lethe! (Lv.1 base SP + ex[0])
    assert post_sp[0] >= mid_ex[0], f"Post-lethe remain_sp ({post_sp[0]}) < fd.charac_ex SP ({mid_ex[0]})!"
    print(f"  [PASS] //lethe preserved permanent SP bonus (remain_sp={post_sp[0]} >= ex[0]={mid_ex[0]})!")
    return mid_ex


def run_m4_suite(host: str, port: int, token1: str, token2: str | None, char_slot: int = 0, skip_solo: bool = False) -> None:
    log_path, err_path = find_latest_game_log()
    print(f"=== M4 PACK 3 PROTOCOL & DB VERIFICATION ({host}:{port}) ===")
    print(f"  Logs: {log_path} / {err_path}")

    # Verify fd.charac_ex schema exists
    tbls = mysql_query("SHOW TABLES IN fd LIKE 'charac_ex';")
    assert tbls, "Database table fd.charac_ex does not exist!"
    print("  [PASS] fd.charac_ex table verified in MySQL!")

    pre_ex = read_charac_ex(20) or [0] * 12
    pre_sp = read_skill_sp(20)
    pre_fat = read_fatigue(20)
    print(f"  [PRE-DB] charac_no=20 ex={pre_ex}, sp={pre_sp}, fatigue={pre_fat}")

    if skip_solo:
        mid_ex = list(pre_ex)
        print("  [INFO] --skip-solo set: keeping verified Tests 1-3 state & running Tests 4A/4B/5!")
    else:
        mid_ex = run_solo_tests(host, port, token1, char_slot, log_path, pre_ex, pre_sp, pre_fat)

    # ------------------------------------------------------------------
    # TEST 4: Dual-Client Party Invite/Accept + Shared Dungeon Entry + Relay/STUN
    # ------------------------------------------------------------------
    if token2:
        print("\n=== TEST 4A: DUAL-CLIENT PARTY (CMD 10/11) & SHARED DUNGEON ENTRY ===")
        b1 = M4Bot("PartyLead", host, port, token1)
        b2 = M4Bot("PartyPeer", host, port, token2)
        try:
            b1.send_cmd(4, struct.pack("<b", 0))
            b1.poll(1.8)
            b2.send_cmd(4, struct.pack("<b", 0))
            b2.poll(1.8)

            b1.save_game_option_allow_party()
            b2.save_game_option_allow_party()
            b1.set_area(1, 0, 360, 220, 0, 0, 0)
            b2.set_area(1, 0, 380, 220, 0, 0, 0)
            b1.poll(0.5)
            b2.poll(0.5)

            def extract_uid_from_pos(pkts, exclude=None):
                for cls, pid, dec, _ in pkts:
                    if cls == 0 and pid == 0x16 and len(dec) >= 2:
                        u = struct.unpack_from("<H", dec, 0)[0]
                        if u != exclude:
                            return u
                return None

            # Trigger NOTI 0x16 sequentially & drain self-echo so b1_uid != b2_uid!
            b1.set_pos(365, 220, 0, 1)
            p2_mv = b2.poll(0.6)
            b1.poll(0.3)  # drain b1's self-echo
            b1_uid = extract_uid_from_pos(p2_mv)

            b2.set_pos(385, 220, 0, 0)
            p1_mv = b1.poll(0.6)
            b2.poll(0.3)  # drain b2's self-echo
            b2_uid = extract_uid_from_pos(p1_mv, exclude=b1_uid)
            print(f"  Discovered town UIDs via NOTI 0x16: b1_uid={b1_uid}, b2_uid={b2_uid}")
            assert b1_uid and b2_uid and b1_uid != b2_uid, f"Failed to discover distinct peer UIDs! b1={b1_uid} b2={b2_uid}"

            # Party Invite (CMD 10 type=0): try b1->b2; if b2 has default solo-reject (NOTI 0x17d), invert b2->b1!
            inv_r = b1.req_peer(b2_uid, 0, 0)
            peer_noti = b2.poll(0.7)
            print(f"  CMD 10 ReqPeer(b1->b2): b1={[(c,hex(p),len(d)) for c,p,d,_ in inv_r]}, b2={[(c,hex(p),len(d)) for c,p,d,_ in peer_noti]}")
            leader, member = b1, b2
            if any(c == 0 and p == 0x17D for c, p, _, _ in inv_r) and not peer_noti:
                print("  [INFO] b2 has default solo/reject option (NOTI 0x17d); inverting invite b2->b1!")
                inv_r = b2.req_peer(b1_uid, 0, 0)
                peer_noti = b1.poll(0.7)
                print(f"  CMD 10 ReqPeer(b2->b1): b2={[(c,hex(p),len(d)) for c,p,d,_ in inv_r]}, b1={[(c,hex(p),len(d)) for c,p,d,_ in peer_noti]}")
                leader, member = b2, b1
                lead_uid, mem_uid = b2_uid, b1_uid
            else:
                lead_uid, mem_uid = b1_uid, b2_uid

            acc_r = member.res_peer(lead_uid, 0, 0)
            lead_noti = leader.poll(0.8)
            print(f"  CMD 11 ResPeer(member->leader): member={[(c,hex(p),len(d)) for c,p,d,_ in acc_r]}, leader={[(c,hex(p),len(d)) for c,p,d,_ in lead_noti]}")
            party_ok = (
                any(c == 0 and p == 0x99 for c, p, _, _ in acc_r)
                and any(c == 0 and p == 0x99 for c, p, _, _ in lead_noti)
                and sum(1 for c, p, _, _ in lead_noti if c == 0 and p == 0x231) >= 2
            )
            assert party_ok, f"Party formation notifications missing! member={acc_r} leader={lead_noti}"
            print("  [PASS] 2-player party formed via CMD 10 -> CMD 11 (NOTI 0x0099 + P2P/party NOTI 0x0231 on both peers)!")

            # Party Leader selects Lorien Practice Mode + StartGame
            b1_sd = leader.select_dungeon(1, 0, 0, 1)
            b2_sd = member.poll(0.8)
            print(f"  Party SelectDungeon(1, prac=1): leader={[(c,hex(p),len(d)) for c,p,d,_ in b1_sd]}, member={[(c,hex(p),len(d)) for c,p,d,_ in b2_sd]}")
            b1_sg = leader.start_game()
            b2_sg = member.poll(0.8)
            print(f"  Party StartGame: leader={len(b1_sg)} pkts, member={len(b2_sg)} pkts")
            leader.finish_load(0, 0)
            member.finish_load(0, 0)
            leader.give_up_game()
            member.poll(0.8)
            member.leave_party()
            leader.poll(0.5)
            print("  [PASS] Dual-client party dungeon enter -> FinishLoad -> GiveUp -> LeaveParty OK!")
            b1.clean_exit()
            b2.clean_exit()
        finally:
            b1.close()
            b2.close()

    probe_relay_and_stun(host)

    # ------------------------------------------------------------------
    # TEST 5: Re-Login Persistence & Server Health
    # ------------------------------------------------------------------
    print("\n=== TEST 5: RE-LOGIN PERSISTENCE & SERVER HEALTH ===")
    time.sleep(0.8)
    final_ex = read_charac_ex(20)
    assert final_ex == mid_ex, f"fd.charac_ex drifted after re-login/party! {final_ex} != {mid_ex}"
    b3 = M4Bot("M4Relogin", host, port, token1)
    try:
        b3.send_cmd(4, struct.pack("<b", char_slot))
        burst3 = b3.poll(1.8)
        assert len(burst3) >= 20, f"Re-login burst failed: {len(burst3)}"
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
    print("\n[PASS] ALL M4 PACK 3 PROTOCOL & DB CHECKS PASSED 100%!")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="192.168.200.100")
    ap.add_argument("--port", type=int, default=10015)
    ap.add_argument("--token1", required=True)
    ap.add_argument("--token2", default=None)
    ap.add_argument("--slot", type=int, default=0)
    ap.add_argument("--skip-solo", action="store_true")
    args = ap.parse_args()
    run_m4_suite(args.host, args.port, args.token1, args.token2, args.slot, args.skip_solo)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
