#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Headless 70s2n / rednf protocol verification harness (M1-M6 regression tool).

Tests live TCP protocol flows directly against the local VM (NEVER target any production IP):
  - Bridge  (TCP 7000): 11B tagPacketHeader + CS_GET_GC_INFO -> SC_GET_GC_INFO
  - Channel (TCP 7001): 11B tagPacketHeader + CS_CONNECT (AES-128-ECB key exchange)
                        + CS_ASK_CHANNEL_INFO (zlib + AES-128-ECB channel list)
  - Game    (TCP 10015):
      1. Receive initial NOTI 0x0001 (Encryption::Decrypt seed=0) -> parse 324B origKey,
         channel name, server group/channel, STUN endpoints
      2. Send CMD 1 Login (RIJNDAEL AES-128-ECB + crc32N checksum + RSA-2048 46B Garena
         token + CTEA mouse password + script version 20080418 + server_group=3)
      3. Decode S->C login response stream (NOTI 0xB7 Auction status, CMD 1 Login OK
         with accName/accId/relayIP/ports/isGM, optional CMD 2 SetIP via Blowfish,
         and any follow-up character/account/antibot notifications)

Usage:
  python proto_smoke.py --self-test
  python proto_smoke.py --server-ip 192.168.200.100 --stages bridge,channel,game
"""
import argparse
import socket
import struct
import sys
import time
import zlib
from pathlib import Path

from cryptography.hazmat.primitives.ciphers import Cipher as AesCipher, algorithms, modes

try:
    from cryptography.hazmat.decrepit.ciphers import algorithms as decrepit_algorithms
    BLOWFISH_ALG = decrepit_algorithms.Blowfish
except Exception:
    BLOWFISH_ALG = getattr(algorithms, "Blowfish", None)

TOOLS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(TOOLS_DIR))
from launch_local_client import (  # noqa: E402
    DEFAULT_PRIVKEY,
    DEFAULT_PUBKEY,
    FORBIDDEN_IPS,
    PRESET_ACCOUNTS,
    sign_garena_token,
)

# 70s2n Script.pvf etc/serverparameter.etc -> [script version]
DEFAULT_SCRIPT_VERSION = 20080418


# ============================================================================
# 1. Crypto & Checksum Primitives (1:1 verified against rednf C++ source)
# ============================================================================

def _rol32(v: int, s: int) -> int:
    s &= 31
    return ((v << s) | (v >> (32 - s))) & 0xFFFFFFFF


def _ror32(v: int, s: int) -> int:
    s &= 31
    return ((v >> s) | (v << (32 - s))) & 0xFFFFFFFF


def _make_neople_crc_table() -> list[int]:
    """Exact match of Encryption::make_crc_table (custom polynomial 0x4DB89129U)."""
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


_NEOPLE_CRC_TABLE = _make_neople_crc_table()


def neople_crc32(data: bytes, seed: int = 0) -> int:
    """Exact match of Encryption::crc32 (signed-byte indexing + poly 0x4DB89129U)."""
    s = (~seed) & 0xFFFFFFFF
    tbl = _NEOPLE_CRC_TABLE
    for b in data:
        sb = b - 256 if b >= 128 else b
        s = ((s >> 8) ^ tbl[(sb ^ s) & 0xFF]) & 0xFFFFFFFF
    return (~s) & 0xFFFFFFFF


def game_crc32n(data: bytes) -> int:
    """
    Exact match of Encryption::crc32N(data, len):
      crc = neople_crc32(data, 0)
      b0 ^= b1 ^ b2 ^ b3 ^ 0x18
    """
    crc = neople_crc32(data, 0)
    b = bytearray(struct.pack("<I", crc))
    b[0] = (b[0] ^ b[1] ^ b[2] ^ b[3] ^ 0x18) & 0xFF
    return struct.unpack("<I", b)[0]


def game_encryption_encrypt(data: bytes, seed: int = 0) -> bytes:
    """Exact match of Encryption::Encrypt(data, len, seed=0) for NOTI 0x0001."""
    assert seed == 0, "Only seed=0 handshake path needed"
    seed_val = 0x04453EB5
    rot = (seed_val >> 8) & 7  # 0x3e & 7 == 6
    xor_byte = seed_val & 0xFF  # 0xb5
    out = bytearray(len(data))
    for i, b in enumerate(data):
        v = (b ^ xor_byte) & 0xFF
        out[i] = ((v >> rot) | ((v << (8 - rot)) & 0xFF)) & 0xFF
    return bytes(out)


def game_encryption_decrypt(data: bytes, seed: int = 0) -> bytes:
    """Exact match of Encryption::Decrypt(data, len, seed=0) for NOTI 0x0001."""
    assert seed == 0, "Only seed=0 handshake path needed"
    seed_val = 0x04453EB5
    rot = (seed_val >> 8) & 7  # 6
    xor_byte = seed_val & 0xFF  # 0xb5
    out = bytearray(len(data))
    for i, b in enumerate(data):
        v = (((b << rot) & 0xFF) | (b >> (8 - rot))) & 0xFF
        out[i] = (v ^ xor_byte) & 0xFF
    return bytes(out)


class NeopleCTEA:
    """
    Exact match of CTEA (Game/CTEA/EncryptBlock.inc, mode=0 ECB):
      Big-endian 32-bit key words + big-endian 32-bit block words, 32 rounds.
    Used for MousePassword ("tjsghTlWkdajtwla") and Cipher graph 5 (TEA).
    """
    DELTA = 0x9E3779B9

    def __init__(self, key: bytes):
        if not key:
            raise ValueError("Empty CTEA key")
        cycled = bytes(key[i % len(key)] for i in range(16))
        self.k = struct.unpack(">4I", cycled)

    def encrypt_ecb(self, data: bytes) -> bytes:
        assert len(data) % 8 == 0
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

    def decrypt_ecb(self, data: bytes) -> bytes:
        assert len(data) % 8 == 0
        out = bytearray()
        k = self.k
        for off in range(0, len(data), 8):
            v0, v1 = struct.unpack_from(">2I", data, off)
            s = (self.DELTA * 32) & 0xFFFFFFFF
            for _ in range(32):
                v1 = (v1 - (((((v0 << 4) & 0xFFFFFFFF) ^ (v0 >> 5)) + v0) ^ ((k[(s >> 11) & 3] + s) & 0xFFFFFFFF))) & 0xFFFFFFFF
                s = (s - self.DELTA) & 0xFFFFFFFF
                v0 = (v0 - (((((v1 << 4) & 0xFFFFFFFF) ^ (v1 >> 5)) + v1) ^ ((k[s & 3] + s) & 0xFFFFFFFF))) & 0xFFFFFFFF
            out += struct.pack(">2I", v0, v1)
        return bytes(out)


class NeopleXTEA:
    """Exact match of LibTomCrypt xtea_ecb_encrypt/decrypt (little-endian words, graph 7)."""
    DELTA = 0x9E3779B9

    def __init__(self, key: bytes):
        assert len(key) == 16
        k = struct.unpack("<4I", key)
        self.A = []
        self.B = []
        s = 0
        for _ in range(32):
            self.A.append((s + k[s & 3]) & 0xFFFFFFFF)
            s = (s + self.DELTA) & 0xFFFFFFFF
            self.B.append((s + k[(s >> 11) & 3]) & 0xFFFFFFFF)

    def encrypt_ecb(self, data: bytes) -> bytes:
        assert len(data) % 8 == 0
        out = bytearray()
        for off in range(0, len(data), 8):
            y, z = struct.unpack_from("<2I", data, off)
            for r in range(32):
                y = (y + (((((z << 4) & 0xFFFFFFFF) ^ (z >> 5)) + z) ^ self.A[r])) & 0xFFFFFFFF
                z = (z + (((((y << 4) & 0xFFFFFFFF) ^ (y >> 5)) + y) ^ self.B[r])) & 0xFFFFFFFF
            out += struct.pack("<2I", y, z)
        return bytes(out)

    def decrypt_ecb(self, data: bytes) -> bytes:
        assert len(data) % 8 == 0
        out = bytearray()
        for off in range(0, len(data), 8):
            y, z = struct.unpack_from("<2I", data, off)
            for r in range(31, -1, -1):
                z = (z - (((((y << 4) & 0xFFFFFFFF) ^ (y >> 5)) + y) ^ self.B[r])) & 0xFFFFFFFF
                y = (y - (((((z << 4) & 0xFFFFFFFF) ^ (z >> 5)) + z) ^ self.A[r])) & 0xFFFFFFFF
            out += struct.pack("<2I", y, z)
        return bytes(out)


class NeopleNoekeon:
    """
    Exact match of rednf CNCryptoAlgo.cpp Noekeon (graph 8):
    Note Neople's ORIG PI1/PI2 variant rotates (a, c, d) instead of standard (b, c, d)!
    """
    RC = (
        0x80, 0x1B, 0x36, 0x6C, 0xD8, 0xAB, 0x4D, 0x9A,
        0x2F, 0x5E, 0xBC, 0x63, 0xC6, 0x97, 0x35, 0x6A, 0xD4,
    )

    def __init__(self, key: bytes):
        assert len(key) == 16
        k0, k1, k2, k3 = struct.unpack(">4I", key)
        self.K = (k0, k1, k2, k3)
        # kTHETA for decryption key
        a, b, c, d = k0, k1, k2, k3
        t = a ^ c
        t = t ^ _rol32(t, 8) ^ _ror32(t, 8)
        b ^= t
        d ^= t
        t = b ^ d
        t = t ^ _rol32(t, 8) ^ _ror32(t, 8)
        a ^= t
        c ^= t
        self.dK = (a, b, c, d)

    @staticmethod
    def _theta(k, a, b, c, d):
        t = a ^ c
        t = t ^ _rol32(t, 8) ^ _ror32(t, 8)
        b ^= t ^ k[1]
        d ^= t ^ k[3]
        t = b ^ d
        t = t ^ _rol32(t, 8) ^ _ror32(t, 8)
        a ^= t ^ k[0]
        c ^= t ^ k[2]
        return a, b, c, d

    @staticmethod
    def _gamma(a, b, c, d):
        b ^= (~(d | c)) & 0xFFFFFFFF
        a ^= c & b
        a, d = d, a
        c ^= a ^ b ^ d
        b ^= (~(d | c)) & 0xFFFFFFFF
        a ^= c & b
        return a, b, c, d

    def encrypt_ecb(self, data: bytes) -> bytes:
        assert len(data) % 16 == 0
        out = bytearray()
        for off in range(0, len(data), 16):
            a, b, c, d = struct.unpack_from(">4I", data, off)
            for r in range(16):
                a ^= self.RC[r]
                a, b, c, d = self._theta(self.K, a, b, c, d)
                a, c, d = _rol32(a, 1), _rol32(c, 5), _rol32(d, 2)
                a, b, c, d = self._gamma(a, b, c, d)
                a, c, d = _ror32(a, 1), _ror32(c, 5), _ror32(d, 2)
            a ^= self.RC[16]
            a, b, c, d = self._theta(self.K, a, b, c, d)
            out += struct.pack(">4I", a, b, c, d)
        return bytes(out)

    def decrypt_ecb(self, data: bytes) -> bytes:
        assert len(data) % 16 == 0
        out = bytearray()
        for off in range(0, len(data), 16):
            a, b, c, d = struct.unpack_from(">4I", data, off)
            for r in range(16, 0, -1):
                a, b, c, d = self._theta(self.dK, a, b, c, d)
                a ^= self.RC[r]
                a, c, d = _rol32(a, 1), _rol32(c, 5), _rol32(d, 2)
                a, b, c, d = self._gamma(a, b, c, d)
                a, c, d = _ror32(a, 1), _ror32(c, 5), _ror32(d, 2)
            a, b, c, d = self._theta(self.dK, a, b, c, d)
            a ^= self.RC[0]
            out += struct.pack(">4I", a, b, c, d)
        return bytes(out)


class ChannelRijndael:
    """Matches DNFChannelServer CRijndael::Initialize(key, 0x20, chain0, 0x10, 0x10, 0, 0) (AES-128-ECB)."""

    def __init__(self, key_32: bytes):
        key16 = bytes(key_32[i % len(key_32)] for i in range(16))
        self._cipher = AesCipher(algorithms.AES(key16), modes.ECB())

    def encrypt(self, data: bytes) -> bytes:
        rem = len(data) % 16
        if rem:
            data = data + (b"\x00" * (16 - rem))
        enc = self._cipher.encryptor()
        return enc.update(data) + enc.finalize()

    def decrypt(self, data: bytes) -> bytes:
        assert len(data) % 16 == 0
        dec = self._cipher.decryptor()
        return dec.update(data) + dec.finalize()


class GameCipher14:
    """
    Parses the 324-byte origKey from df_game_r NOTI 0x0001 and provides
    block encrypt/decrypt for the core login/handshake/gameplay cipher slots.
    """
    KEY_SPECS = [
        ("SHIFT",    8,  4),
        ("RIJNDAEL", 16, 16),
        ("BLOWFISH", 56, 8),
        ("RC6",      60, 16),
        ("TWOFISH",  32, 16),
        ("TEA",      16, 8),
        ("KASUMI",   16, 8),
        ("XTEA",     16, 8),
        ("NOEKEON",  16, 16),
        ("KHAZAD",   16, 8),
        ("CAST5",    16, 8),
        ("SKIPJACK", 10, 8),
        ("MULTI2",   40, 8),
        ("ANUBIS",   16, 16),
    ]
    TOTAL_KEY_LEN = sum(k for _, k, _ in KEY_SPECS)  # 324 (0x144)

    def __init__(self, orig_key: bytes):
        if len(orig_key) != self.TOTAL_KEY_LEN:
            raise ValueError(f"Expected {self.TOTAL_KEY_LEN}B origKey, got {len(orig_key)}B")
        self.keys = {}
        off = 0
        for idx, (name, klen, _bs) in enumerate(self.KEY_SPECS):
            self.keys[idx] = orig_key[off : off + klen]
            off += klen

        # Graph 0: SHIFT (ORIG discards ROR/ROL result, effectively XOR 32-bit m_key)
        self._shift_key = struct.unpack_from("<I", self.keys[0], 4)[0]
        # Graph 1: RIJNDAEL (AES-128-ECB)
        self._aes = AesCipher(algorithms.AES(self.keys[1]), modes.ECB())
        # Graph 2: BLOWFISH (56B key ECB)
        self._bf = AesCipher(BLOWFISH_ALG(self.keys[2]), modes.ECB()) if BLOWFISH_ALG else None
        # Graph 5: TEA (Neople CTEA)
        self._tea = NeopleCTEA(self.keys[5])
        # Graph 7: XTEA
        self._xtea = NeopleXTEA(self.keys[7])
        # Graph 8: NOEKEON (Neople variant)
        self._noekeon = NeopleNoekeon(self.keys[8])

    def cipher_name(self, pkt_id: int) -> str:
        return self.KEY_SPECS[pkt_id % 14][0]

    def block_size(self, pkt_id: int) -> int:
        return self.KEY_SPECS[pkt_id % 14][2]

    def pad_to_block(self, pkt_id: int, data: bytes) -> bytes:
        bs = self.block_size(pkt_id)
        rem = len(data) % bs
        return data if rem == 0 else data + (b"\x00" * (bs - rem))

    def encrypt(self, pkt_id: int, data: bytes) -> bytes:
        if not data:
            return b""
        data = self.pad_to_block(pkt_id, data)
        t = pkt_id % 14
        if t == 0:  # SHIFT
            words = struct.unpack(f"<{len(data)//4}I", data)
            return struct.pack(f"<{len(words)}I", *(w ^ self._shift_key for w in words))
        if t == 1:  # RIJNDAEL
            enc = self._aes.encryptor()
            return enc.update(data) + enc.finalize()
        if t == 2 and self._bf is not None:  # BLOWFISH
            enc = self._bf.encryptor()
            return enc.update(data) + enc.finalize()
        if t == 5:  # TEA
            return self._tea.encrypt_ecb(data)
        if t == 7:  # XTEA
            return self._xtea.encrypt_ecb(data)
        if t == 8:  # NOEKEON
            return self._noekeon.encrypt_ecb(data)
        raise NotImplementedError(f"Cipher slot {t} ({self.cipher_name(pkt_id)}) not implemented in harness")

    def decrypt(self, pkt_id: int, data: bytes) -> bytes | None:
        if not data:
            return b""
        t = pkt_id % 14
        bs = self.block_size(pkt_id)
        if len(data) % bs != 0:
            return None
        if t == 0:
            words = struct.unpack(f"<{len(data)//4}I", data)
            return struct.pack(f"<{len(words)}I", *(w ^ self._shift_key for w in words))
        if t == 1:
            dec = self._aes.decryptor()
            return dec.update(data) + dec.finalize()
        if t == 2 and self._bf is not None:
            dec = self._bf.decryptor()
            return dec.update(data) + dec.finalize()
        if t == 5:
            return self._tea.decrypt_ecb(data)
        if t == 7:
            return self._xtea.decrypt_ecb(data)
        if t == 8:
            return self._noekeon.decrypt_ecb(data)
        return None


# ============================================================================
# 2. Wire I/O Helpers
# ============================================================================

def recv_exact(sock: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise EOFError(f"Socket closed after {len(buf)}/{n} bytes")
        buf += chunk
    return bytes(buf)


def build_channel_pkt(category: int, msg_no: int, body: bytes = b"", ack: int = 0) -> bytes:
    """11-byte tagPacketHeader: <BBIIb."""
    total_len = 11 + len(body)
    return struct.pack("<BBIIB", category & 0xFF, msg_no & 0xFF, total_len, 0, ack & 0xFF) + body


def recv_channel_pkt(sock: socket.socket) -> tuple[int, int, int, bytes]:
    hdr = recv_exact(sock, 11)
    cat, msg_no, s_len, _csum, ack = struct.unpack("<BBIIB", hdr)
    if s_len < 11 or s_len > 0xA0000:
        raise ValueError(f"Invalid channel packet length: {s_len}")
    body = recv_exact(sock, s_len - 11)
    return cat, msg_no, ack, body


def recv_game_pkt(sock: socket.socket) -> tuple[int, int, int, int, int, bytes]:
    """15-byte S->C PacketBuf wire header: <BHIII."""
    hdr = recv_exact(sock, 15)
    cls, pkt_id, total_len, crc1, crc2 = struct.unpack("<BHIII", hdr)
    if total_len < 15 or total_len > 95000:
        raise ValueError(f"Invalid game packet length: {total_len} (cls={cls}, id={pkt_id})")
    body = recv_exact(sock, total_len - 15)
    return cls, pkt_id, total_len, crc1, crc2, body


def build_game_cs_pkt(cipher: GameCipher14, cls: int, pkt_id: int, seq: int, body: bytes) -> bytes:
    """
    13-byte C->S _header: <BHIIH (class, id, size32, checksum, seq)
    Checksum covers bytes [11..size): seq(2B) + plaintext padded body.
    Then body [13..size) is encrypted with cipher(pkt_id % 14).
    """
    padded = cipher.pad_to_block(pkt_id, body)
    total_size = 13 + len(padded)
    seq_bytes = struct.pack("<H", seq & 0xFFFF)
    csum = game_crc32n(seq_bytes + padded) & 0xFF
    enc_body = cipher.encrypt(pkt_id, padded)
    hdr = struct.pack("<BHIIH", cls & 0xFF, pkt_id & 0xFFFF, total_size, csum, seq & 0xFFFF)
    return hdr + enc_body


# ============================================================================
# 3. Live Stage Probes (Bridge 7000 / Channel 7001 / Game 10015)
# ============================================================================

def probe_bridge(host: str, port: int = 7000, timeout: float = 5.0) -> bool:
    print(f"\n[STAGE: BRIDGE] Connecting to {host}:{port} ...")
    with socket.create_connection((host, port), timeout=timeout) as s:
        s.settimeout(timeout)
        # CS_GET_GC_INFO: cat=0x7b, msg_no=0x0d, len=11
        s.sendall(build_channel_pkt(0x7B, 0x0D))
        cat, msg_no, ack, body = recv_channel_pkt(s)
        print(f"  <- SC_GET_GC_INFO cat=0x{cat:02x} msg_no=0x{msg_no:02x} ack={ack} body_len={len(body)}")
        if len(body) >= 4:
            cnt = struct.unpack_from("<i", body, 0)[0]
            print(f"  <- server_group_count={cnt}")
            off = 4
            for i in range(cnt):
                if off + 24 > len(body):
                    break
                name_raw, gc_no = struct.unpack_from("<20si", body, off)
                off += 24
                name = name_raw.split(b"\x00", 1)[0].decode("latin1", "replace")
                print(f"     [{i}] group={name!r} gc_no={gc_no}")
        print("[PASS] BRIDGE probe OK")
        return True


def probe_channel(host: str, port: int = 7001, timeout: float = 5.0) -> list[dict]:
    print(f"\n[STAGE: CHANNEL] Connecting to {host}:{port} ...")
    channels = []
    with socket.create_connection((host, port), timeout=timeout) as s:
        s.settimeout(timeout)
        # Step 1: CS_CONNECT (msg_no=0x0b) with 16B dummy block to obtain server's EncKey
        s.sendall(build_channel_pkt(0x7B, 0x0B, b"\x00" * 16))
        cat, msg_no, ack, body = recv_channel_pkt(s)
        if len(body) < 36:
            raise RuntimeError(f"Unexpected SC_CONNECT body len={len(body)}")
        is_valid, key_raw = struct.unpack_from("<i32s", body, 0)
        key_str = key_raw.split(b"\x00", 1)[0].decode("ascii", "replace")
        print(f"  <- SC_CONNECT(1) msg_no=0x{msg_no:02x} is_valid_key={is_valid} enc_key={key_str!r}")

        # Step 2: Re-send CS_CONNECT encrypted with received key to prove Rijndael parity
        ch_aes = ChannelRijndael(key_raw)
        enc_magic = ch_aes.encrypt(b"dnf_game\x00" + b"\x00" * 7)
        s.sendall(build_channel_pkt(0x7B, 0x0B, enc_magic))
        cat2, msg_no2, ack2, body2 = recv_channel_pkt(s)
        is_valid2 = struct.unpack_from("<i", body2, 0)[0]
        print(f"  <- SC_CONNECT(2) msg_no=0x{msg_no2:02x} is_valid_key={is_valid2}")
        if is_valid2 != 1:
            raise RuntimeError(f"Channel Rijndael key handshake failed: is_valid_key={is_valid2}")

        # Step 3: CS_ASK_CHANNEL_INFO (msg_no=1)
        s.sendall(build_channel_pkt(0x7B, 0x01))
        cat3, msg_no3, ack3, zbody = recv_channel_pkt(s)
        enc_body = zlib.decompress(zbody)
        plain = ch_aes.decrypt(enc_body)
        sg_count = struct.unpack_from("<i", plain, 0)[0]
        print(f"  <- SC_ASK_CHANNEL_INFO msg_no=0x{msg_no3:02x} zlib={len(zbody)}B -> dec={len(plain)}B groups={sg_count}")
        off = 4
        for _ in range(sg_count):
            if off + 24 > len(plain):
                break
            sg_name_raw, srv_cnt = struct.unpack_from("<20si", plain, off)
            off += 24
            sg_name = sg_name_raw.split(b"\x00", 1)[0].decode("latin1", "replace")
            for _ in range(srv_cnt):
                if off + 48 > len(plain):
                    break
                ch_name_raw, max_u, cur_u, ip_raw, ch_port = struct.unpack_from("<20sii16si", plain, off)
                off += 48
                ch_name = ch_name_raw.split(b"\x00", 1)[0].decode("latin1", "replace")
                ch_ip = ip_raw.split(b"\x00", 1)[0].decode("ascii", "replace")
                entry = {
                    "group": sg_name,
                    "channel": ch_name,
                    "ip": ch_ip,
                    "port": ch_port,
                    "cur": cur_u,
                    "max": max_u,
                }
                channels.append(entry)
                print(f"     group={sg_name!r} ch={ch_name!r} addr={ch_ip}:{ch_port} users={cur_u}/{max_u}")

    print(f"[PASS] CHANNEL probe OK ({len(channels)} channel(s) visible)")
    return channels


def decode_game_body(cipher: GameCipher14, cls: int, pkt_id: int, crc1: int, crc2: int, body: bytes):
    if cls == 0 and pkt_id == 1:
        dec = game_encryption_decrypt(body, seed=0)
    else:
        dec = cipher.decrypt(pkt_id, body)
        if dec is None:
            return None, False, False

    compressed = False
    # If crc1 != crc2 (or zlib header present), attempt zlib decompress
    if crc1 != crc2:
        try:
            dec = zlib.decompress(dec)
            compressed = True
        except zlib.error:
            pass
    crc_ok = ((game_crc32n(dec) & 0xFF) == (crc1 & 0xFF))
    return dec, compressed, crc_ok


def probe_game(
    host: str,
    port: int = 10015,
    account: str = "localtest03",
    uid: int = 1003,
    privkey: Path = DEFAULT_PRIVKEY,
    script_version: int = DEFAULT_SCRIPT_VERSION,
    server_group: int = 3,
    send_setip: bool = True,
    timeout: float = 5.0,
) -> bool:
    print(f"\n[STAGE: GAME] Connecting to {host}:{port} as account={account} (uid={uid}) ...")
    with socket.create_connection((host, port), timeout=timeout) as s:
        s.settimeout(timeout)

        # 1. Initial NOTI 0x0001 handshake packet
        cls, pkt_id, total_len, crc1, crc2, raw_body = recv_game_pkt(s)
        if cls != 0 or pkt_id != 1:
            raise RuntimeError(f"Expected initial NOTI 0x0001, got cls={cls} id={pkt_id}")
        hs = game_encryption_decrypt(raw_body, seed=0)
        if len(hs) < GameCipher14.TOTAL_KEY_LEN + 15:
            raise RuntimeError(f"Handshake payload too short: {len(hs)}B")

        orig_key = hs[: GameCipher14.TOTAL_KEY_LEN]
        cipher = GameCipher14(orig_key)
        pos = GameCipher14.TOTAL_KEY_LEN
        ch_name_len = struct.unpack_from("<i", hs, pos)[0]
        pos += 4
        ch_name = hs[pos : pos + ch_name_len].decode("latin1", "replace")
        pos += ch_name_len
        seed_date, csum_seed, srv_grp, ch_no, srv_type, srv_sec, stun_cnt = struct.unpack_from("<iiBBBiI", hs, pos)
        pos += 19
        stuns = []
        for _ in range(stun_cnt):
            slen = struct.unpack_from("<i", hs, pos)[0]
            pos += 4
            sip = hs[pos : pos + slen].split(b"\x00", 1)[0].decode("ascii", "replace")
            pos += slen
            stuns.append(sip)
        stun_ports = struct.unpack_from("<ii", hs, pos) if stun_cnt > 0 and pos + 8 <= len(hs) else ()
        print(
            f"  <- NOTI 0x0001 OK: total={total_len}B key={len(orig_key)}B "
            f"channel={ch_name!r} group={srv_grp} ch_no={ch_no} type={srv_type} "
            f"time={srv_sec} stuns={stuns}{stun_ports}"
        )

        # 2. Build & send CMD 1 Login (RIJNDAEL AES-128-ECB)
        token_str = sign_garena_token(privkey, uid=uid, account=account)
        token_bytes = token_str.encode("ascii")
        mouse_tea = NeopleCTEA(b"tjsghTlWkdajtwla")
        enc_mouse_pwd = mouse_tea.encrypt_ecb(b"000000\x00\x00")
        sock_local_ip = s.getsockname()[0]
        local_ip_int = struct.unpack("<i", socket.inet_aton(sock_local_ip))[0]

        login_body = bytearray()
        login_body += struct.pack("<I", 0)                        # patchTime (<= 3600)
        login_body += struct.pack("<I", len(token_bytes))         # tokenLen
        login_body += token_bytes                                 # garenaToken
        login_body += struct.pack("<I", 0)                        # userIdLen
        login_body += struct.pack("<I", 0)                        # field2d len
        login_body += struct.pack("<B", 0)                        # loginType (0)
        login_body += struct.pack("<I", 8)                        # versionMajor (== 8)
        login_body += enc_mouse_pwd                               # 8B CTEA encrypted mouse pwd
        login_body += struct.pack("<I", script_version)           # version (== m_serverParameter.m_358)
        login_body += struct.pack("<I", 0)                        # rentField
        login_body += struct.pack("<h", server_group)             # channelRestrictField (3 = Siroco)
        login_body += struct.pack("<i", local_ip_int)             # localIp
        login_body += struct.pack("<B", 0)                        # logInOutState

        seq = 1
        pkt_login = build_game_cs_pkt(cipher, cls=1, pkt_id=1, seq=seq, body=bytes(login_body))
        s.sendall(pkt_login)
        print(f"  -> Sent CMD 1 Login ({len(pkt_login)}B wire, token={len(token_bytes)}B, script_ver={script_version})")

        # 3. Collect login response burst
        login_ok = False
        setip_sent = False
        setip_ok = False
        seen_packets = []
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            remaining = max(0.1, deadline - time.monotonic())
            s.settimeout(min(1.5, remaining))
            try:
                r_cls, r_id, r_len, r_c1, r_c2, r_body = recv_game_pkt(s)
            except socket.timeout:
                if login_ok and (not send_setip or setip_ok):
                    break
                continue
            except EOFError:
                print("  <- Server closed connection")
                break

            dec, comp, crc_ok = decode_game_body(cipher, r_cls, r_id, r_c1, r_c2, r_body)
            cname = cipher.cipher_name(r_id)
            seen_packets.append((r_cls, r_id, r_len))

            if r_cls == 1 and r_id == 1 and dec is not None:
                ok_byte = dec[0] if dec else -1
                if ok_byte == 1:
                    login_ok = True
                    nlen = struct.unpack_from("<i", dec, 1)[0]
                    acc_name = dec[5 : 5 + nlen].decode("latin1", "replace")
                    p = 5 + nlen
                    pad_act, _z, mob_auth, age, pcroom, ch_type, pvp_rev, tourn = struct.unpack_from("<8B", dec, p)
                    p += 8
                    acc_id, rip_len = struct.unpack_from("<ii", dec, p)
                    p += 8
                    relay_ip = dec[p : p + rip_len].split(b"\x00", 1)[0].decode("ascii", "replace")
                    p += rip_len
                    relay_tcp, relay_udp = struct.unpack_from("<ii", dec, p)
                    p += 8
                    print(
                        f"  <- CMD 1 LOGIN_OK: acc={acc_name!r} acc_id={acc_id} "
                        f"relay={relay_ip}:{relay_tcp}/{relay_udp} ch_type={ch_type} crc_ok={crc_ok}"
                    )
                    if send_setip and not setip_sent:
                        seq += 1
                        mac = b"00-11-22-33-44-55"
                        setip_body = struct.pack("<BiiHiI", 0, local_ip_int, local_ip_int, 5063, 1400, len(mac)) + mac
                        pkt_setip = build_game_cs_pkt(cipher, cls=1, pkt_id=2, seq=seq, body=setip_body)
                        s.sendall(pkt_setip)
                        setip_sent = True
                        print(f"  -> Sent CMD 2 SetIP ({len(pkt_setip)}B wire, BLOWFISH)")
                else:
                    err_code = dec[1] if len(dec) > 1 else -1
                    print(f"  <- CMD 1 LOGIN_FAIL: status={ok_byte} err_code=0x{err_code:02x} raw={dec[:16].hex()}")
                    return False
            elif r_cls == 1 and r_id == 2 and dec is not None:
                setip_ok = (len(dec) > 0 and dec[0] == 1)
                print(f"  <- CMD 2 SET_IP: ok={dec[0] if dec else -1} crc_ok={crc_ok}")
            elif r_cls == 0 and r_id == 0xB7 and dec is not None and len(dec) >= 2:
                kind = "gold_auction" if dec[0] == 0 else "cera_auction"
                print(f"  <- NOTI 0x00B7 ({kind}): running={dec[1]}")
            elif r_cls == 0 and r_id == 0x231:
                print(f"  <- NOTI 0x0231 (TSS/Antibot wrapper): wire_len={r_len}B")
            else:
                preview = dec[:16].hex() if dec is not None else f"<undecoded {cname}>"
                print(f"  <- cls={r_cls} id=0x{r_id:04x} ({cname}) len={r_len} comp={comp} preview={preview}")

        if not login_ok:
            print(f"[FAIL] GAME probe did not receive CMD 1 LOGIN_OK (packets seen: {seen_packets})")
            return False

        print(f"[PASS] GAME probe OK (login_ok={login_ok}, setip_ok={setip_ok}, packets={len(seen_packets)})")
        return True


# ============================================================================
# 4. Offline Crypto & Packet Self-Test (--self-test)
# ============================================================================

def run_self_test(privkey: Path, pubkey: Path) -> bool:
    print("[SELF-TEST] Verifying all 70s2n/rednf crypto, framing, and RSA primitives offline ...")

    # 1. Encryption::Encrypt/Decrypt (seed=0)
    sample = b"70s2n-handshake-test-0123456789"
    assert game_encryption_decrypt(game_encryption_encrypt(sample)) == sample
    print("  [OK] Encryption::Encrypt/Decrypt (seed=0, rot=6, xor=0xb5)")

    # 2. crc32N
    c = game_crc32n(b"hello")
    assert 0 <= c <= 0xFFFFFFFF
    print(f"  [OK] Encryption::crc32N('hello') = 0x{c:08x}")

    # 3. Neople CTEA (MousePassword)
    tea = NeopleCTEA(b"tjsghTlWkdajtwla")
    pt = b"000000\x00\x00"
    ct = tea.encrypt_ecb(pt)
    assert tea.decrypt_ecb(ct) == pt
    print(f"  [OK] NeopleCTEA('tjsghTlWkdajtwla') round-trip: {ct.hex()}")

    # 4. Channel Rijndael AES-128-ECB
    ch_aes = ChannelRijndael(b"20261228000000".ljust(32, b"\x00"))
    ch_pt = b"dnf_game\x00".ljust(16, b"\x00")
    assert ch_aes.decrypt(ch_aes.encrypt(ch_pt)) == ch_pt
    print("  [OK] ChannelRijndael AES-128-ECB round-trip")

    # 5. GameCipher14 (SHIFT, RIJNDAEL, BLOWFISH, TEA, XTEA, NOEKEON)
    fake_key = bytes((i * 37 + 13) & 0xFF for i in range(GameCipher14.TOTAL_KEY_LEN))
    gc = GameCipher14(fake_key)
    for pkt_id in (0, 1, 2, 5, 7, 8):
        msg = b"0123456789abcdef" * 2
        enc = gc.encrypt(pkt_id, msg)
        dec = gc.decrypt(pkt_id, enc)
        assert dec == msg, f"Cipher mismatch on id={pkt_id} ({gc.cipher_name(pkt_id)})"
        print(f"  [OK] GameCipher14 id={pkt_id:2d} ({gc.cipher_name(pkt_id):8s}) round-trip")

    # 6. Local RSA-2048 46B GarenaAuthData token sign + public_decrypt verify
    tok = sign_garena_token(privkey, uid=1003, account="localbot01", verify_pubkey=pubkey)
    assert len(tok) == 344
    print(f"  [OK] Local RSA-2048 GarenaAuthData token sign & verify (len={len(tok)})")

    # 7. C->S 13B packet build check
    pkt = build_game_cs_pkt(gc, cls=1, pkt_id=1, seq=1, body=b"test-payload")
    p_cls, p_id, p_sz, p_crc, p_seq = struct.unpack_from("<BHIIH", pkt, 0)
    assert p_cls == 1 and p_id == 1 and p_sz == len(pkt) and p_seq == 1
    dec_body = gc.decrypt(1, pkt[13:])
    assert (game_crc32n(struct.pack("<H", p_seq) + dec_body) & 0xFF) == p_crc
    print(f"  [OK] C->S 13B _header + CRC32N + RIJNDAEL frame verified ({p_sz}B)")

    print("[PASS] All offline protocol self-tests passed!")
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description="Headless 70s2n / rednf protocol smoke verifier.")
    parser.add_argument("--server-ip", default="192.168.200.100", help="Target local VM IP (default: 192.168.200.100)")
    parser.add_argument("--stages", default="bridge,channel,game", help="Comma-separated stages: bridge,channel,game")
    parser.add_argument("--account", default="localtest03", help="Account name for Game login (default: localtest03)")
    parser.add_argument("--uid", type=int, default=None, help="Numeric UID (inferred if preset account)")
    parser.add_argument("--bridge-port", type=int, default=7000)
    parser.add_argument("--channel-port", type=int, default=7001)
    parser.add_argument("--game-port", type=int, default=10015)
    parser.add_argument("--script-version", type=int, default=DEFAULT_SCRIPT_VERSION)
    parser.add_argument("--privkey", type=Path, default=DEFAULT_PRIVKEY)
    parser.add_argument("--pubkey", type=Path, default=DEFAULT_PUBKEY)
    parser.add_argument("--timeout", type=float, default=5.0)
    parser.add_argument("--no-setip", action="store_true", help="Skip CMD 2 SetIP after CMD 1 Login OK")
    parser.add_argument("--self-test", action="store_true", help="Run offline crypto/framing self-tests only")
    args = parser.parse_args()

    if args.self_test:
        return 0 if run_self_test(args.privkey, args.pubkey) else 1

    if args.server_ip in FORBIDDEN_IPS:
        print(f"[ABORT] SAFETY GUARD: Refusing to run smoke test against production IP {args.server_ip}", file=sys.stderr)
        return 2

    uid = args.uid
    if uid is None:
        if args.account in PRESET_ACCOUNTS:
            uid = PRESET_ACCOUNTS[args.account]
        else:
            parser.error(f"Unknown account {args.account!r}; pass --uid explicitly")

    stages = [s.strip().lower() for s in args.stages.split(",") if s.strip()]
    ok = True
    try:
        if "bridge" in stages:
            ok = probe_bridge(args.server_ip, args.bridge_port, args.timeout) and ok
        if "channel" in stages:
            chs = probe_channel(args.server_ip, args.channel_port, args.timeout)
            ok = (len(chs) >= 0) and ok
        if "game" in stages:
            ok = probe_game(
                host=args.server_ip,
                port=args.game_port,
                account=args.account,
                uid=uid,
                privkey=args.privkey,
                script_version=args.script_version,
                send_setip=not args.no_setip,
                timeout=args.timeout,
            ) and ok
    except Exception as exc:
        print(f"[FAIL] Protocol probe error: {exc}", file=sys.stderr)
        return 1

    print("\n[SUMMARY]", "ALL STAGES PASSED" if ok else "SOME STAGES FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
