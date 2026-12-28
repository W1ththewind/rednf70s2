#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Configure native DNF启动.exe + Conn_server.ini inside rednf_local\\test_client\\ (Option A).

What this script does (100% local-only, ZERO modifications to original client or production):
  1. Physically copies <ORIG_CLIENT_DIR>\\DNF启动.exe ->
     <LOCAL_WORKSPACE>\\test_client\\DNF启动.exe
     (verifies hardlink count == 1 so original client can NEVER be mutated).
  2. Patches ONLY the two 512-byte NUL-terminated uppercase ASCII hex RSA-2048 slots
     inside test_client\\DNF启动.exe:
       - 0x0e254f (512 B): RSA modulus N
       - 0x0e2750 (512 B): RSA private exponent D
     using local <LOCAL_WORKSPACE>\\keys\\privatekey.pem
     (e = 010001 at 0x0e2951 already matches).
  3. Generates EPL-encrypted (CEncryptFile 4KB-page RC4, key via --conn-ini-key / REDNF_CONN_INI_KEY)
     <LOCAL_WORKSPACE>\\test_client\\Conn_server.ini
     pointing strictly to the local VM MySQL (192.168.200.100:3306).
  4. Performs full cryptographic + decryption + leak + safety self-verification.

Both test_client\\DNF启动.exe and launch_local_client.py / M1-M6 regression suites
share the exact same local RSA-2048 keypair and work side-by-side without restarting df_game_r.
"""
import argparse
import base64
import hashlib
import os
import struct
import sys
from pathlib import Path

from cryptography.hazmat.primitives import serialization

sys.path.insert(0, str(Path(__file__).resolve().parent))
from launch_local_client import (  # noqa: E402
    DEFAULT_PRIVKEY,
    DEFAULT_PUBKEY,
    DEFAULT_TEST_CLIENT,
    FORBIDDEN_IPS,
    rsa_public_decrypt_pkcs1,
)

PROD_CLIENT_DIR = Path(os.environ.get("REDNF_ORIG_CLIENT_DIR", str(DEFAULT_TEST_CLIENT.parent.parent / "client")))
ORIG_LAUNCHER_MD5 = os.environ.get("REDNF_ORIG_LAUNCHER_MD5", "")
ORIG_MODULUS_PREFIX = os.environ.get("REDNF_ORIG_MODULUS_PREFIX", "").encode("ascii")

RSA_N_OFF = 0x0E254F
RSA_D_OFF = 0x0E2750
RSA_E_OFF = 0x0E2951
RSA_HEX_LEN = 512
DEFAULT_CONN_INI_KEY = os.environ.get("REDNF_CONN_INI_KEY", "").encode("ascii")


def _rc4_ksa(key: bytes) -> list:
    s = list(range(256))
    j = 0
    klen = len(key)
    for i in range(256):
        j = (j + s[i] + key[i % klen]) & 0xFF
        s[i], s[j] = s[j], s[i]
    return [s, 0, 0]


def _rc4_skip(st: list, n: int) -> None:
    s, i, j = st
    for _ in range(n):
        i = (i + 1) & 0xFF
        j = (j + s[i]) & 0xFF
        s[i], s[j] = s[j], s[i]
    st[1], st[2] = i, j


def _rc4_xor(st: list, data: bytes) -> bytes:
    s, i, j = st
    out = bytearray(len(data))
    for idx, b in enumerate(data):
        i = (i + 1) & 0xFF
        j = (j + s[i]) & 0xFF
        s[i], s[j] = s[j], s[i]
        out[idx] = b ^ s[(s[i] + s[j]) & 0xFF]
    st[1], st[2] = i, j
    return bytes(out)


def epl_crypt_file(data: bytes, password: bytes = DEFAULT_CONN_INI_KEY) -> bytes:
    """
    Exact implementation of EPL krnln CEncryptFile::CryptBuffer (VA 0x426bc0)
    & pair-swapped-reversed MD5 hash helper (VA 0x426dc0). Symmetric encrypt/decrypt.
    """
    h = hashlib.md5(password).hexdigest().encode("ascii")
    md5_rev = bytearray(h)
    for i in range(0, 32, 2):
        md5_rev[i], md5_rev[i + 1] = md5_rev[i + 1], md5_rev[i]
    md5_rev.reverse()
    md5_32 = bytes(md5_rev)

    num_pages = (len(data) + 0xFFF) // 0x1000
    st_master = _rc4_ksa(password)
    page_seeds = _rc4_xor(st_master, b"\x00" * (num_pages * 4 + 4))

    out = bytearray()
    for page_idx in range(num_pages):
        k0 = struct.unpack_from("<I", page_seeds, page_idx * 4)[0]
        page_key = struct.pack("<I", k0) + md5_32 + struct.pack("<I", k0 ^ page_idx)
        st_page = _rc4_ksa(page_key)
        _rc4_skip(st_page, 0x24)
        chunk = data[page_idx * 0x1000 : (page_idx + 1) * 0x1000]
        out.extend(_rc4_xor(st_page, chunk))
    return bytes(out)


def verify_safe_paths(test_client_dir: Path, server_ip: str) -> None:
    if server_ip in FORBIDDEN_IPS:
        raise ValueError(f"SAFETY ABORT: Refusing forbidden production IP {server_ip}")
    resolved_tc = test_client_dir.resolve()
    resolved_prod = PROD_CLIENT_DIR.resolve()
    if resolved_tc == resolved_prod or resolved_prod in resolved_tc.parents:
        raise ValueError(f"SAFETY ABORT: Refusing to write inside production client dir {resolved_prod}")
    if not resolved_tc.exists():
        raise FileNotFoundError(f"Missing test_client directory: {resolved_tc}")


def patch_local_launcher(
    src_exe: Path,
    dst_exe: Path,
    privkey_path: Path,
    pubkey_path: Path,
) -> dict:
    raw = src_exe.read_bytes()
    src_md5 = hashlib.md5(raw).hexdigest()
    if ORIG_LAUNCHER_MD5 and src_md5 != ORIG_LAUNCHER_MD5:
        raise RuntimeError(f"Unexpected source DNF启动.exe MD5: {src_md5} != {ORIG_LAUNCHER_MD5}")

    # Verify exact pre-patch sentinels before modifying any byte
    assert raw[RSA_N_OFF - 1] == 0x00 and raw[RSA_N_OFF + RSA_HEX_LEN] == 0x00, "Missing NUL guards around RSA N slot"
    assert raw[RSA_D_OFF - 1] == 0x00 and raw[RSA_D_OFF + RSA_HEX_LEN] == 0x00, "Missing NUL guards around RSA D slot"
    assert raw[RSA_E_OFF : RSA_E_OFF + 7] == b"010001\x00", "Unexpected RSA E slot"
    if ORIG_MODULUS_PREFIX:
        assert raw[RSA_N_OFF : RSA_N_OFF + len(ORIG_MODULUS_PREFIX)] == ORIG_MODULUS_PREFIX, "Unexpected original N prefix"

    priv = serialization.load_pem_private_key(privkey_path.read_bytes(), password=None)
    nums = priv.private_numbers()
    pub_nums = nums.public_numbers
    if pub_nums.e != 65537:
        raise ValueError(f"Local privatekey.pem public exponent {pub_nums.e} != 65537 (010001)")
    n_hex = f"{pub_nums.n:0512X}".encode("ascii")
    d_hex = f"{nums.d:0512X}".encode("ascii")
    assert len(n_hex) == RSA_HEX_LEN and len(d_hex) == RSA_HEX_LEN

    patched = bytearray(raw)
    patched[RSA_N_OFF : RSA_N_OFF + RSA_HEX_LEN] = n_hex
    patched[RSA_D_OFF : RSA_D_OFF + RSA_HEX_LEN] = d_hex

    # Remove existing file first to guarantee physical independent file (never overwrite a hardlink)
    if dst_exe.exists():
        dst_exe.unlink()
    dst_exe.write_bytes(bytes(patched))

    # Re-read from disk & perform full self-verification
    st = os.stat(dst_exe)
    assert st.st_nlink == 1, f"SAFETY FAIL: {dst_exe} hardlink count is {st.st_nlink} != 1"
    disk = dst_exe.read_bytes()
    assert len(disk) == len(raw), f"Patched size mismatch: {len(disk)} != {len(raw)}"
    assert disk[RSA_N_OFF - 1] == 0x00 and disk[RSA_N_OFF + RSA_HEX_LEN] == 0x00
    assert disk[RSA_D_OFF - 1] == 0x00 and disk[RSA_D_OFF + RSA_HEX_LEN] == 0x00
    assert disk[RSA_E_OFF : RSA_E_OFF + 7] == b"010001\x00"
    if ORIG_MODULUS_PREFIX:
        assert ORIG_MODULUS_PREFIX not in disk, "Original RSA modulus still present in patched launcher!"
    for bad_ip in FORBIDDEN_IPS:
        assert bad_ip.encode("ascii") not in disk, f"Blocked IP {bad_ip} found in patched launcher!"

    # Mathematical & token round-trip verification using exact DNF启动.exe template (VA 0x40314f)
    n_disk = int(disk[RSA_N_OFF : RSA_N_OFF + RSA_HEX_LEN].decode("ascii"), 16)
    d_disk = int(disk[RSA_D_OFF : RSA_D_OFF + RSA_HEX_LEN].decode("ascii"), 16)
    e_disk = int(disk[RSA_E_OFF : RSA_E_OFF + 6].decode("ascii"), 16)
    assert e_disk == 65537
    probe_m = 0x0123456789ABCDEF1122334455667788
    assert pow(pow(probe_m, d_disk, n_disk), e_disk, n_disk) == probe_m, "RSA math verify failed!"

    # Simulate DNF启动.exe's exact 46B token construction for UID=1001 and verify against publickey.pem
    # 0x0e23ac = "0001" + "FF"*207 (418 hex chars); separator "00" + 8-hex UID = 10 hex chars; 0x0e2357 = 84 hex chars -> 512 hex chars (256B)
    uid_hex = f"00{1001:08X}"
    tail_hex = disk[0x0E2357 : 0x0E2357 + 84].decode("ascii")
    pad_hex = disk[0x0E23AC : 0x0E23AC + 418].decode("ascii")
    em_hex = pad_hex + uid_hex + tail_hex
    assert len(em_hex) == 512, f"Unexpected launcher EM hex len: {len(em_hex)}"
    ct = pow(int(em_hex, 16), d_disk, n_disk).to_bytes(256, "big")
    tok_b64 = base64.b64encode(ct).decode("ascii")
    dec_plain = rsa_public_decrypt_pkcs1(pubkey_path, base64.b64decode(tok_b64))
    assert len(dec_plain) == 46 and struct.unpack_from(">I", dec_plain, 0)[0] == 1001, \
        f"Launcher token decrypt mismatch against {pubkey_path}!"

    pub_der = serialization.load_pem_public_key(pubkey_path.read_bytes()).public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    return {
        "dst": str(dst_exe),
        "size": len(disk),
        "nlink": st.st_nlink,
        "md5": hashlib.md5(disk).hexdigest(),
        "modulus_prefix": n_hex[:16].decode("ascii"),
        "pubkey_der_sha256": hashlib.sha256(pub_der).hexdigest(),
    }


def write_local_conn_ini(
    dst_ini: Path,
    server_ip: str,
    db_user: str,
    db_pass: str,
    init_cera: int,
    init_cera_point: int,
    conn_ini_key: bytes,
) -> dict:
    plain_text = (
        "[QQ]\r\n"
        f"username={db_user}\r\n"
        f"password={db_pass}\r\n"
        f"DB={init_cera}\r\n"
        f"DD={init_cera_point}\r\n"
        f"ServerIP={server_ip}\r\n"
    )
    plain_bytes = plain_text.encode("gb18030")
    if not conn_ini_key:
        raise ValueError("Missing --conn-ini-key (or env REDNF_CONN_INI_KEY)")
    enc_bytes = epl_crypt_file(plain_bytes, conn_ini_key)

    if dst_ini.exists():
        dst_ini.unlink()
    dst_ini.write_bytes(enc_bytes)

    st = os.stat(dst_ini)
    assert st.st_nlink == 1, f"SAFETY FAIL: {dst_ini} hardlink count is {st.st_nlink} != 1"
    disk_enc = dst_ini.read_bytes()
    disk_dec = epl_crypt_file(disk_enc, conn_ini_key)
    assert disk_dec == plain_bytes, "Conn_server.ini round-trip decrypt mismatch!"
    for bad_ip in FORBIDDEN_IPS:
        b_ip = bad_ip.encode("ascii")
        assert b_ip not in disk_dec and b_ip not in disk_enc

    return {
        "dst": str(dst_ini),
        "size": len(disk_enc),
        "nlink": st.st_nlink,
        "md5": hashlib.md5(disk_enc).hexdigest(),
        "lines": disk_dec.decode("gb18030").splitlines(),
    }


def scan_test_client_for_prod_ip(test_client_dir: Path) -> list[str]:
    leaks = []
    # Check all root config/ini/data/exe/txt files and plugins/*.ini
    targets = [
        p for p in test_client_dir.iterdir()
        if p.is_file() and p.suffix.lower() in (".ini", ".data", ".txt", ".cfg", ".xml")
    ]
    targets.append(test_client_dir / "DNF启动.exe")
    plugins_dir = test_client_dir / "plugins"
    if plugins_dir.exists():
        targets.extend(p for p in plugins_dir.iterdir() if p.is_file() and p.suffix.lower() in (".ini", ".cfg", ".txt"))
    for p in targets:
        if not p.exists():
            continue
        raw_p = p.read_bytes()
        for bad_ip in FORBIDDEN_IPS:
            if bad_ip.encode("ascii") in raw_p:
                leaks.append(str(p))
    return leaks


def main() -> int:
    ap = argparse.ArgumentParser(description="Set up local Option A DNF启动.exe & Conn_server.ini in rednf_local\\test_client\\.")
    ap.add_argument("--server-ip", default="192.168.200.100", help="Local VM IPv4 (default: 192.168.200.100)")
    ap.add_argument("--db-user", default="game", help="Local VM MySQL user (default: game)")
    ap.add_argument("--db-pass", default=os.environ.get("REDNF_DB_PASS", "CHANGE_ME_DB_PASS"), help="Local VM MySQL password (or env REDNF_DB_PASS)")
    ap.add_argument("--conn-ini-key", default=os.environ.get("REDNF_CONN_INI_KEY", ""), help="EPL Conn_server.ini key (or env REDNF_CONN_INI_KEY)")
    ap.add_argument("--init-cera", type=int, default=500000, help="Initial D币 (DB=) on registration (default: 500000)")
    ap.add_argument("--init-cera-point", type=int, default=500000, help="Initial 代币券 (DD=) on registration (default: 500000)")
    ap.add_argument("--test-client", type=Path, default=DEFAULT_TEST_CLIENT)
    ap.add_argument("--privkey", type=Path, default=DEFAULT_PRIVKEY)
    ap.add_argument("--pubkey", type=Path, default=DEFAULT_PUBKEY)
    args = ap.parse_args()

    verify_safe_paths(args.test_client, args.server_ip)

    src_exe = PROD_CLIENT_DIR / "DNF启动.exe"
    dst_exe = args.test_client / "DNF启动.exe"
    dst_ini = args.test_client / "Conn_server.ini"

    print(f"=== SETTING UP LOCAL OPTION A LAUNCHER ({args.test_client} -> {args.server_ip}) ===")
    exe_info = patch_local_launcher(src_exe, dst_exe, args.privkey, args.pubkey)
    print(f"  [PASS] Patched DNF启动.exe: size={exe_info['size']}B nlink={exe_info['nlink']} md5={exe_info['md5']}")
    print(f"         local RSA N prefix={exe_info['modulus_prefix']}... pubkey_der_sha256={exe_info['pubkey_der_sha256']}")
    print("         RSA math + 46B token decrypt against local publickey.pem: PASS")

    ini_info = write_local_conn_ini(
        dst_ini, args.server_ip, args.db_user, args.db_pass, args.init_cera, args.init_cera_point, args.conn_ini_key.encode("ascii")
    )
    print(f"  [PASS] Generated EPL-encrypted Conn_server.ini: size={ini_info['size']}B nlink={ini_info['nlink']} md5={ini_info['md5']}")
    print(f"         round-trip decrypted lines={ini_info['lines']}")

    leaks = scan_test_client_for_prod_ip(args.test_client)
    assert not leaks, f"SAFETY FAIL: Blocked production IP found in: {leaks}"
    print("  [PASS] Production IP leak scan across test_client configs & launcher: 0 hits")
    print("\n[PASS] Local native DNF启动.exe + Conn_server.ini ready!")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
