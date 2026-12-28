#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Zero-modification local 70s2n client launcher.
Updates test_client\\0725.ini & mlpz.data to point to the local VM IP,
signs a 46-byte GarenaAuthData RSA-2048 token with local privatekey.pem,
and launches rednf_local\\test_client\\dnf.exe <Base64Token>.

NEVER modifies C:\\Entertainment\\sifu\\70s2n\\client\\ and refuses production IP.
"""
import argparse
import base64
import os
import re
import struct
import subprocess
import sys
import time
import zlib
from pathlib import Path

from cryptography.hazmat.primitives import serialization


BASE_DIR = Path(os.environ.get("REDNF_LOCAL_DIR", str(Path(__file__).resolve().parent.parent)))
DEFAULT_TEST_CLIENT = BASE_DIR / "test_client"
DEFAULT_PRIVKEY = BASE_DIR / "keys" / "privatekey.pem"
DEFAULT_PUBKEY = BASE_DIR / "keys" / "publickey.pem"
FORBIDDEN_IPS = {ip.strip() for ip in os.environ.get("REDNF_BLOCKED_PROD_IP", "").split(",") if ip.strip()}

PRESET_ACCOUNTS = {
    "localtest01": 1001,
    "localtest02": 1002,
    "localtest03": 1003,
    "localtest04": 1004,
    "localbot01": 1003,
    "localbot02": 1004,
}


def build_garena_plaintext(
    uid: int,
    account: str,
    timestamp: int | None = None,
    gca_type: int = 0x0104,
    gold_member: int = 3,
    pad2b: int = 3,
    mobile_auth: int = 1,
) -> bytes:
    """
    Build exact 46-byte big-endian GarenaAuthData plaintext matching
    DNF启动.exe and df_game_r Taiwan::AuthGarenaToken::decrypt().
    Note: decrypt() copies (decrypted.size() - 1) = 45 bytes (+0x00..+0x2c),
    so byte[44] lands on m_mobileAuth (+0x2c) and byte[45] is trailing sentinel.
    """
    if timestamp is None:
        timestamp = int(time.time())
    uname_raw = account.encode("ascii")
    if len(uname_raw) >= 32:
        raise ValueError(f"Account name too long (max 31 ASCII bytes): {account!r}")
    uname_padded = uname_raw.ljust(32, b"\x00")
    plain = struct.pack(
        ">I32sIHBBBB",
        uid & 0xFFFFFFFF,
        uname_padded,
        timestamp & 0xFFFFFFFF,
        gca_type & 0xFFFF,
        gold_member & 0xFF,
        pad2b & 0xFF,
        mobile_auth & 0xFF,
        1,  # trailing 46th byte stripped by decrypt()'s `decrypted.size() - 1`
    )
    assert len(plain) == 46
    return plain


def rsa_private_encrypt_pkcs1(privkey_path: Path, plaintext: bytes) -> bytes:
    """
    Exact equivalent of OpenSSL RSA_private_encrypt(len, in, out, rsa, RSA_PKCS1_PADDING).
    Uses PKCS#1 v1.5 Block Type 1 padding: 0x00 || 0x01 || 0xFF*ps_len || 0x00 || plaintext,
    then raw textbook RSA private exponentiation m^d mod n.
    """
    priv = serialization.load_pem_private_key(privkey_path.read_bytes(), password=None)
    nums = priv.private_numbers()
    n = nums.public_numbers.n
    d = nums.d
    k = (n.bit_length() + 7) // 8
    ps_len = k - len(plaintext) - 3
    if ps_len < 8:
        raise ValueError("Plaintext too long for RSA PKCS#1 v1.5 padding")
    em = b"\x00\x01" + (b"\xff" * ps_len) + b"\x00" + plaintext
    m = int.from_bytes(em, "big")
    c = pow(m, d, n)
    return c.to_bytes(k, "big")


def rsa_public_decrypt_pkcs1(pubkey_path: Path, ciphertext: bytes) -> bytes:
    """Verify helper: exact equivalent of OpenSSL RSA_public_decrypt(..., RSA_PKCS1_PADDING)."""
    pub = serialization.load_pem_public_key(pubkey_path.read_bytes())
    nums = pub.public_numbers()
    n = nums.n
    e = nums.e
    k = (n.bit_length() + 7) // 8
    if len(ciphertext) != k:
        raise ValueError(f"Ciphertext length {len(ciphertext)} != RSA size {k}")
    c = int.from_bytes(ciphertext, "big")
    m = pow(c, e, n)
    em = m.to_bytes(k, "big")
    if em[:2] != b"\x00\x01":
        raise ValueError("Invalid PKCS#1 v1.5 Type 1 header")
    sep = em.find(b"\x00", 2)
    if sep < 10 or any(b != 0xFF for b in em[2:sep]):
        raise ValueError("Invalid PKCS#1 v1.5 padding bytes")
    return em[sep + 1 :]


def sign_garena_token(
    privkey_path: Path,
    uid: int,
    account: str,
    timestamp: int | None = None,
    verify_pubkey: Path | None = None,
) -> str:
    plain = build_garena_plaintext(uid=uid, account=account, timestamp=timestamp)
    ct = rsa_private_encrypt_pkcs1(privkey_path, plain)
    if verify_pubkey is not None and verify_pubkey.exists():
        dec = rsa_public_decrypt_pkcs1(verify_pubkey, ct)
        if dec != plain:
            raise RuntimeError("RSA round-trip self-verification failed!")
    return base64.b64encode(ct).decode("ascii")


def update_test_client_server_ip(test_client_dir: Path, server_ip: str) -> None:
    if server_ip in FORBIDDEN_IPS:
        raise ValueError(f"SAFETY ABORT: Refusing to target forbidden production IP {server_ip}")

    resolved = test_client_dir.resolve()
    prod_client = Path(os.environ.get("REDNF_ORIG_CLIENT_DIR", str(BASE_DIR.parent / "client"))).resolve()
    if resolved == prod_client or prod_client in resolved.parents:
        raise ValueError(f"SAFETY ABORT: Refusing to touch production client dir {prod_client}")

    # 1. Update 0725.ini (GB18030)
    ini_path = resolved / "0725.ini"
    if not ini_path.exists():
        raise FileNotFoundError(f"Missing {ini_path}; run setup_test_client.ps1 first")
    text = ini_path.read_bytes().decode("gb18030")
    new_text, count = re.subn(r"(?m)^Server\s*=\s*[^\r\n]*", f"Server={server_ip}", text)
    if count == 0:
        raise RuntimeError(f"Could not find Server= line in {ini_path}")
    ini_path.write_bytes(new_text.encode("gb18030"))

    # 2. Update mlpz.data (0d 0f 3e 03 + u32 le len + zlib)
    mlpz_path = resolved / "mlpz.data"
    db_pass = os.environ.get("REDNF_DB_PASS", "CHANGE_ME_DB_PASS")
    payload = f"{server_ip}\r\ngame\r\n{db_pass}\r\n85\r\n".encode("ascii")
    blob = b"\x0d\x0f\x3e\x03" + struct.pack("<I", len(payload)) + zlib.compress(payload)
    mlpz_path.write_bytes(blob)

    # 3. Clean stale username.ini if present
    uname_ini = resolved / "username.ini"
    if uname_ini.exists():
        uname_ini.unlink()


def launch_one(
    test_client_dir: Path,
    privkey_path: Path,
    pubkey_path: Path | None,
    account: str,
    uid: int,
    server_ip: str,
    dry_run: bool,
) -> subprocess.Popen | None:
    token = sign_garena_token(
        privkey_path=privkey_path,
        uid=uid,
        account=account,
        verify_pubkey=pubkey_path,
    )
    dnf_exe = test_client_dir / "dnf.exe"
    if not dnf_exe.exists():
        raise FileNotFoundError(f"Missing {dnf_exe}; run setup_test_client.ps1 first")

    print(f"[AUTH] account={account} uid={uid} server={server_ip} token_len={len(token)}")
    if dry_run:
        print(f"[DRY-RUN] token={token[:48]}...{token[-16:]}")
        print(f"[DRY-RUN] cmd={dnf_exe} <token> (cwd={test_client_dir})")
        return None

    proc = subprocess.Popen(
        [str(dnf_exe), token],
        cwd=str(test_client_dir),
    )
    print(f"[LAUNCH] Started dnf.exe PID={proc.pid} for {account} (uid={uid})")
    return proc


def main() -> int:
    parser = argparse.ArgumentParser(description="Launch isolated 70s2n test_client against local rednf VM.")
    parser.add_argument("--account", default="localtest01", help="Account name (default: localtest01)")
    parser.add_argument("--uid", type=int, default=None, help="Numeric UID (default: inferred from preset account)")
    parser.add_argument("--server-ip", default="127.0.0.1", help="Local VM / server IPv4 address")
    parser.add_argument("--dual", action="store_true", help="Launch both localtest01 (1001) and localtest02 (1002)")
    parser.add_argument("--test-client", type=Path, default=DEFAULT_TEST_CLIENT, help="Isolated test_client directory")
    parser.add_argument("--privkey", type=Path, default=DEFAULT_PRIVKEY, help="Local RSA-2048 privatekey.pem")
    parser.add_argument("--pubkey", type=Path, default=DEFAULT_PUBKEY, help="Local RSA-2048 publickey.pem (for self-check)")
    parser.add_argument("--dry-run", action="store_true", help="Update config & self-verify token without launching dnf.exe")
    args = parser.parse_args()

    update_test_client_server_ip(args.test_client, args.server_ip)
    print(f"[CFG] Updated {args.test_client / '0725.ini'} and mlpz.data -> Server={args.server_ip}")

    if args.dual:
        launch_one(args.test_client, args.privkey, args.pubkey, "localtest01", 1001, args.server_ip, args.dry_run)
        if not args.dry_run:
            time.sleep(3.0)
        launch_one(args.test_client, args.privkey, args.pubkey, "localtest02", 1002, args.server_ip, args.dry_run)
    else:
        uid = args.uid
        if uid is None:
            if args.account in PRESET_ACCOUNTS:
                uid = PRESET_ACCOUNTS[args.account]
            else:
                parser.error(f"Unknown account {args.account!r}; pass --uid explicitly or use one of {sorted(PRESET_ACCOUNTS)}")
        launch_one(args.test_client, args.privkey, args.pubkey, args.account, uid, args.server_ip, args.dry_run)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
