#!/usr/bin/env python3
import argparse
import select
import socket
import struct
import subprocess
import sys
import time
import zlib

# ============================================================================
# Exact Neople CRC32 (poly 0x4db89129U, NOT IEEE 0xEDB88320!) + 1-byte fold
# ============================================================================
def _make_neople_crc_table():
    tbl = [0] * 256
    crc = 1
    bit = 0x80
    while bit != 0:
        crc = ((crc >> 1) ^ (0x4DB89129 if (crc & 1) else 0)) & 0xFFFFFFFF
        j = 0
        while j < 0x100:
            tbl[bit + j] = (tbl[j] ^ crc) & 0xFFFFFFFF
            j += bit * 2
        bit >>= 1
    return tbl

NEOPLE_CRC_TABLE = _make_neople_crc_table()

def neople_crc32(data: bytes, seed: int = 0) -> int:
    s = (~seed) & 0xFFFFFFFF
    tbl = NEOPLE_CRC_TABLE
    for b in data:
        sb = b - 256 if b >= 128 else b
        s = ((s >> 8) ^ tbl[(sb ^ s) & 0xFF]) & 0xFFFFFFFF
    return (~s) & 0xFFFFFFFF

def neople_crc32n(data: bytes) -> int:
    crc = neople_crc32(data, 0)
    b = bytearray(struct.pack("<I", crc))
    b[0] = (b[0] ^ b[1] ^ b[2] ^ b[3] ^ 0x18) & 0xFF
    return struct.unpack("<I", b)[0]

def decrypt_seed0(data: bytes) -> bytes:
    out = bytearray(len(data))
    for i, b in enumerate(data):
        v = (((b << 6) & 0xFF) | (b >> 2)) & 0xFF
        out[i] = (v ^ 0xB5) & 0xFF
    return bytes(out)

class NeopleCTEA:
    DELTA = 0x9E3779B9
    def __init__(self, key: bytes):
        cycled = bytes(key[i % len(key)] for i in range(16))
        self.k = struct.unpack(">4I", cycled)
    def encrypt_ecb(self, data: bytes) -> bytes:
        out = bytearray()
        k = self.k
        for off in range(0, len(data), 8):
            v0, v1 = struct.unpack_from(">2I", data, off)
            s = 0
            for _ in range(32):
                v0 = (v0 + (((((v1 << 4) & 0xFFFFFFFF) ^ (v1 >> 5)) + v1) ^ ((k[s & 3] + s) & 0xFFFFFFFF))) & 0xFFFFFFFF
                s = (s + self.DELTA) & 0xFFFFFFFF
                v1 = (v1 + (((((v0 << 4) & 0xFFFFFFFF) ^ (v0 >> 5)) + v0) ^ ((k[(s >> 11) & 3] + s) & 0xFFFFFFFF))) & 0xFFFFFFFF
            out += struct.pack(">2I", v0, v1)
        return bytes(out)

class NativeCipher14:
    """Exact 1:1 14-cipher bridge via 32-bit /opt/rednf_runtime/tools/dnf_cipher_helper."""
    def __init__(self, key334: bytes):
        self.proc = subprocess.Popen(
            ["/opt/rednf_runtime/tools/dnf_cipher_helper"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        )
        ok, _ = self._rpc(0, 0, key334)
        assert ok == 1, f"Cipher init failed for len={len(key334)}"

    def _rpc(self, op: int, pkt_id: int, data: bytes):
        self.proc.stdin.write(struct.pack("<BHI", op, pkt_id & 0xFFFF, len(data)) + data)
        self.proc.stdin.flush()
        hdr = self.proc.stdout.read(5)
        if len(hdr) < 5:
            raise RuntimeError("dnf_cipher_helper EOF")
        ok, olen = struct.unpack("<BI", hdr)
        out = self.proc.stdout.read(olen) if olen else b""
        return ok, out

    def adjusted_len(self, pkt_id: int, raw_len: int) -> int:
        ok, out = self._rpc(3, pkt_id, b"")
        # Wait: op=3 uses len field! Let's pass dummy or query directly via encrypt
        return raw_len

    def pad_encrypt(self, pkt_id: int, body: bytes):
        # Query adjusted size by sending len in hdr? Simpler: op=1 pads internally!
        # Wait: we need exact padded plaintext for crc32N! Let's get block size per pkt_id % 14!
        BS = (4, 16, 8, 16, 16, 16, 8, 8, 16, 8, 8, 8, 8, 16)
        bs = BS[pkt_id % 14]
        rem = len(body) % bs
        padded = body if rem == 0 else body + (b"\x00" * (bs - rem))
        ok, ct = self._rpc(1, pkt_id, padded)
        assert ok == 1 and len(ct) == len(padded), f"Encrypt failed id={pkt_id}"
        return padded, ct

    def decrypt(self, pkt_id: int, data: bytes) -> bytes:
        if not data:
            return b""
        ok, pt = self._rpc(2, pkt_id, data)
        assert ok == 1, f"Decrypt failed id={pkt_id} len={len(data)}"
        return pt

    def close(self):
        try:
            self.proc.stdin.close()
            self.proc.wait(timeout=2)
        except Exception:
            pass

def recv_exact(sock, n):
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise EOFError("socket closed")
        buf += chunk
    return bytes(buf)

class DnfBot:
    def __init__(self, name, host, port, token_str):
        self.name = name
        self.sock = socket.create_connection((host, port), timeout=5.0)
        self.sock.settimeout(5.0)
        self.seq = 0
        self.acc_id = 0
        self.uid = 0
        self.charac_no = 0
        self.events = []  # collected (cls, id, dec_bytes)

        # Handshake NOTI 0x0001
        cls, pid, tlen, c1, c2, raw = self._recv_raw()
        assert cls == 0 and pid == 1, f"Expected NOTI 1, got ({cls},{pid})"
        hs = decrypt_seed0(raw)
        self.cipher = NativeCipher14(hs[:334])
        self.local_ip_int = struct.unpack("<i", socket.inet_aton(self.sock.getsockname()[0]))[0]
        print(f"[{self.name}] Connected & handshake OK (key=334B)")
        self._login(token_str)

    def _recv_raw(self):
        hdr = recv_exact(self.sock, 15)
        cls, pid, tlen, c1, c2 = struct.unpack("<BHIII", hdr)
        body = recv_exact(self.sock, tlen - 15)
        return cls, pid, tlen, c1, c2, body

    def send_cmd(self, pkt_id: int, body: bytes):
        self.seq += 1
        padded, enc = self.cipher.pad_encrypt(pkt_id, body)
        total_size = 13 + len(padded)
        seq_bytes = struct.pack("<H", self.seq & 0xFFFF)
        csum = neople_crc32n(seq_bytes + padded) & 0xFF
        hdr = struct.pack("<BHIIH", 1, pkt_id & 0xFFFF, total_size, csum, self.seq & 0xFFFF)
        self.sock.sendall(hdr + enc)

    def poll(self, duration=0.8):
        end = time.monotonic() + duration
        got = []
        while time.monotonic() < end:
            rem = max(0.02, end - time.monotonic())
            r, _, _ = select.select([self.sock], [], [], min(0.1, rem))
            if not r:
                continue
            cls, pid, tlen, c1, c2, raw = self._recv_raw()
            if cls == 0 and pid == 1:
                dec = decrypt_seed0(raw)
            elif cls == 0 and pid in (0x231, 0x165):
                dec = raw  # TSS/Antibot wrapper is unencrypted variable-length blob
            else:
                BS = (4, 16, 8, 16, 16, 16, 8, 8, 16, 8, 8, 8, 8, 16)
                bs = BS[pid % 14]
                if len(raw) % bs == 0:
                    dec = self.cipher.decrypt(pid, raw)
                else:
                    dec = raw
            if c1 != c2:
                try:
                    dec = zlib.decompress(dec)
                except zlib.error:
                    pass
            crc_ok = ((neople_crc32n(dec) & 0xFF) == (c1 & 0xFF))
            got.append((cls, pid, dec, crc_ok))
            self.events.append((cls, pid, dec, crc_ok))
        return got

    def _login(self, token_str: str):
        tb = token_str.encode("ascii")
        enc_mp = NeopleCTEA(b"tjsghTlWkdajtwla").encrypt_ecb(b"000000\x00\x00")
        body = bytearray()
        body += struct.pack("<II", 0, len(tb)) + tb
        body += struct.pack("<IIB", 0, 0, 0)
        body += struct.pack("<I", 8) + enc_mp
        body += struct.pack("<IIhiB", 20080418, 0, 3, self.local_ip_int, 0)
        self.send_cmd(1, bytes(body))
        pkts = self.poll(1.2)
        ok = False
        for cls, pid, dec, crc_ok in pkts:
            if cls == 1 and pid == 1 and len(dec) > 1 and dec[0] == 1:
                ok = True
                nlen = struct.unpack_from("<i", dec, 1)[0]
                p = 5 + nlen + 8
                self.acc_id = struct.unpack_from("<i", dec, p)[0]
                print(f"[{self.name}] CMD 1 LOGIN_OK acc_id={self.acc_id} crc_ok={crc_ok}")
        assert ok, f"[{self.name}] Login failed! pkts={[(c,p,len(d)) for c,p,d,_ in pkts]}"

        # CMD 2 SetIP (fire-and-forget; server logs DisPatcher_SetIP without S->C CMD 2 reply)
        mac = b"00-11-22-33-44-55"
        setip_body = struct.pack("<BiiHiI", 1, self.local_ip_int, self.local_ip_int, 5063, 1400, len(mac)) + mac
        self.send_cmd(2, setip_body)
        self.poll(0.4)
        print(f"[{self.name}] CMD 2 SET_IP sent")

    def select_charac(self, slot=0):
        self.send_cmd(4, struct.pack("<b", slot))
        pkts = self.poll(2.2)
        print(f"[{self.name}] CMD 4 SELECT_CHARAC burst: {len(pkts)} packets (incl 0x163/0x186/0x12c)")
        assert len(pkts) >= 20, f"[{self.name}] SELECT_CHARAC failed! only {len(pkts)} pkts"

    def set_area(self, vill, area, x, y, z=0, prev_vill=0, prev_area=0):
        body = struct.pack("<bbHHbHH", vill, area, x, y, z, prev_vill, prev_area)
        self.send_cmd(38, body)
        return self.poll(1.0)

    def set_pos(self, x, y, z=0, direction=1):
        body = struct.pack("<HHbH", x, y, z, direction)
        self.send_cmd(37, body)

    def send_chat(self, text: str, msg_type=0):
        raw = text.encode("gbk")
        body = struct.pack("<bHIi", msg_type, 0, 0, len(raw)) + raw
        self.send_cmd(17, body)

    def close(self):
        try:
            self.sock.close()
        except Exception:
            pass
        self.cipher.close()

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="192.168.200.100")
    ap.add_argument("--port", type=int, default=10015)
    ap.add_argument("--tok1", required=True)
    ap.add_argument("--tok2", required=True)
    args = ap.parse_args()

    bot1 = DnfBot("HeroM1Test", args.host, args.port, args.tok1)
    bot2 = DnfBot("HeroM2Peer", args.host, args.port, args.tok2)
    try:
        bot1.select_charac(0)
        bot2.select_charac(0)

        print("\n=== STEP 1: BOTH ENTER ELVENGUARD (vill=1, area=0) ===")
        p1 = bot1.set_area(1, 0, 350, 220, 0, 0, 0)
        p2 = bot2.set_area(1, 0, 390, 230, 0, 0, 0)
        p1_extra = bot1.poll(0.8)
        for tag, lst in [("HeroM1Test_init", p1), ("HeroM2Peer_init", p2), ("HeroM1Test_after_peer", p1_extra)]:
            print(f"  {tag}: {[(c, hex(p), len(d), d[:20].hex()) for c, p, d, _ in lst if p in (0x17, 0x18)]}")

        # Verify mutual area enter notifications:
        # - HeroM1Test receives NOTI 0x17 (peer entered area) AFTER HeroM2Peer joins!
        # - HeroM2Peer receives NOTI 0x18 (area user list) containing HeroM1Test's entry!
        b1_peer_noti = [d for c, p, d, _ in p1_extra if c == 0 and p == 0x17]
        b2_user_list = [d for c, p, d, _ in p2 if c == 0 and p == 0x18]
        b1_empty_list = [d for c, p, d, _ in p1 if c == 0 and p == 0x18]
        print(f"[CHECK VISIBILITY] HeroM1Test got peer NOTI 0x17={len(b1_peer_noti)>=1} | HeroM2Peer NOTI 0x18 len={len(b2_user_list[0]) if b2_user_list else 0} > empty {len(b1_empty_list[0]) if b1_empty_list else 0}")
        assert len(b1_peer_noti) >= 1 and len(b2_user_list) >= 1 and len(b2_user_list[0]) > len(b1_empty_list[0]), "Mutual visibility check failed!"

        print("\n=== STEP 2: BIDIRECTIONAL MOVEMENT SYNC (CMD 37 -> NOTI 0x16) ===")
        bot1.set_pos(520, 240, 0, 1)
        got2 = bot2.poll(0.8)
        move1_seen = []
        for c, p, d, _ in got2:
            if c == 0 and p == 0x16 and len(d) >= 9:
                uid, x, y, z, dr = struct.unpack_from("<HHHbh", d, 0)
                move1_seen.append((uid, x, y, z, dr))
        print(f"HeroM2Peer received NOTI 0x16 from HeroM1Test: {move1_seen}")
        assert any(x == 520 and y == 240 and dr == 1 for _, x, y, _, dr in move1_seen), f"Bot2 missed Bot1 move! got={[(c,hex(p),d[:16].hex()) for c,p,d,_ in got2]}"

        bot2.set_pos(480, 260, 0, 0)
        got1 = bot1.poll(0.8)
        move2_seen = []
        for c, p, d, _ in got1:
            if c == 0 and p == 0x16 and len(d) >= 9:
                uid, x, y, z, dr = struct.unpack_from("<HHHbh", d, 0)
                move2_seen.append((uid, x, y, z, dr))
        print(f"HeroM1Test received NOTI 0x16 from HeroM2Peer: {move2_seen}")
        assert any(x == 480 and y == 260 and dr == 0 for _, x, y, _, dr in move2_seen), f"Bot1 missed Bot2 move! got={[(c,hex(p),d[:16].hex()) for c,p,d,_ in got1]}"

        print("\n=== STEP 3: BIDIRECTIONAL TOWN CHAT (ASCII + CHINESE GBK -> NOTI 0x0C) ===")
        msg_ascii = "Hello M2 Dual Sync!"
        bot1.send_chat(msg_ascii, msg_type=3)
        chat_got2 = bot2.poll(0.8)
        found_ascii = any(c == 0 and p == 0x0C and msg_ascii.encode("gbk") in d for c, p, d, _ in chat_got2)
        print(f"HeroM2Peer received ASCII chat ({msg_ascii!r}): {found_ascii}")
        assert found_ascii, f"Bot2 missed ASCII chat! got={[(c,hex(p),d[:40]) for c,p,d,_ in chat_got2]}"

        msg_cn = "本地70s2n双开城镇同步成功"
        bot2.send_chat(msg_cn, msg_type=3)
        chat_got1 = bot1.poll(0.8)
        found_cn = any(c == 0 and p == 0x0C and msg_cn.encode("gbk") in d for c, p, d, _ in chat_got1)
        print(f"HeroM1Test received Chinese GBK chat ({msg_cn!r}): {found_cn}")
        assert found_cn, f"Bot1 missed Chinese chat! got={[(c,hex(p),d[:40]) for c,p,d,_ in chat_got1]}"

        print("\n=== STEP 4: TOWN AREA TRANSITION (vill=1, area=0 -> area=1) ===")
        area_pkts = bot1.set_area(1, 1, 200, 220, 0, 1, 0)
        b2_leave_pkts = bot2.poll(0.6)
        area_ok = any(c == 0 and p in (0x17, 0x18) for c, p, d, _ in area_pkts)
        print(f"HeroM1Test area transition (1,0 -> 1,1) ok={area_ok} | HeroM2Peer saw leave pkts={[(c,hex(p),len(d)) for c,p,d,_ in b2_leave_pkts]}")
        assert area_ok, f"Area transition failed! pkts={[(c,hex(p),d[:16].hex()) for c,p,d,_ in area_pkts]}"

        print("\n[PASS] ALL M2 DUAL-CLIENT TOWN/VISIBILITY/MOVE/CHAT/AREA CHECKS PASSED!")
    finally:
        bot1.close()
        bot2.close()

if __name__ == "__main__":
    main()
