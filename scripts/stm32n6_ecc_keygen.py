#!/usr/bin/env python3
#
# Tool for generating elliptic curve public/private key pairs for Secure Boot on STM32N6.
#
# Copyright 2026 Phoenix Systems
# Author: Jacek Maksymowicz
#
# SPDX-License-Identifier: BSD-3-Clause
#


import argparse
from enum import Enum
import logging
from pathlib import Path
import struct
import hashlib
import subprocess
from typing import NamedTuple
import getpass


class CurveParams(NamedTuple):
    name: str
    # Because we only support a few curves there's no point including a whole ASN.1 decoder. Instead, we will check
    # if the start of the DER file (until the beginning of raw public key data) is as expected.
    # This is less flexible, but safe - we can be certain that the public key will follow after this prefix.
    derPrefix: bytes
    pubKeyBytes: int


# Note: Keys in this dict correspond to algorithm identifiers expected by BootROM. Do not change them.
AVAILABLE_CURVES = {
    1: CurveParams("prime256v1", bytes.fromhex("3059301306072a8648ce3d020106082a8648ce3d03010703420004"), 64),
    2: CurveParams("brainpoolP256t1", bytes.fromhex("305a301406072a8648ce3d020106092b240303020801010803420004"), 64),
    3: CurveParams("secp384r1", bytes.fromhex("3076301006072a8648ce3d020106052b8104002203620004"), 96),
    4: CurveParams("brainpoolP384t1", bytes.fromhex("307a301406072a8648ce3d020106092b240303020801010c03620004"), 96),
}


class VerifyOptions(Enum):
    NONE = 0  # Do not do manual verification
    FIRST = 1  # Manually verify only the first key
    ALL = 2  # Manually verify all keys


class OpenSSLOperations:
    def __init__(self, curve: CurveParams, openssl_path=Path("openssl")) -> None:
        self.openssl_path = openssl_path
        self.curve = curve

    def generate_private_key(self):
        cmd = (self.openssl_path, "ecparam", "-genkey", "-name", self.curve.name, "-noout", "-outform", "PEM")
        proc = subprocess.run(cmd, capture_output=True, check=True)
        return proc.stdout

    def load_private_key(self, in_path: Path):
        cmd = (self.openssl_path, "ec", "-in", in_path, "-outform", "PEM")
        proc = subprocess.run(cmd, stdin=subprocess.PIPE, capture_output=True, check=True)
        private_key = proc.stdout

        cmd = (self.openssl_path, "ec", "-noout", "-text")
        proc = subprocess.run(cmd, capture_output=True, check=True, input=private_key)
        meta = proc.stdout.decode()
        if self.curve.name not in meta:
            raise RuntimeError("Loaded key uses different curve than selected")

        return private_key

    def output_private_key(self, private_key: bytes, out: Path, password: str):
        cmd = (self.openssl_path, "ec", "-aes256", "-passout", f"pass:{password}", "-out", out)
        subprocess.run(cmd, capture_output=True, check=True, input=private_key)

    def output_public_key(self, private_key: bytes, out: Path):
        cmd = (self.openssl_path, "ec", "-pubout", "-out", out)
        subprocess.run(cmd, capture_output=True, check=True, input=private_key)

    def get_public_key_DER(self, private_key: bytes):
        cmd = (self.openssl_path, "ec", "-pubout", "-outform", "DER")
        proc = subprocess.run(cmd, capture_output=True, check=True, input=private_key)
        return proc.stdout

    def get_public_key_raw(self, private_key: bytes):
        der = self.get_public_key_DER(private_key)
        if not der.startswith(self.curve.derPrefix):
            raise ValueError("Unexpected public key format")

        raw_pub_key = der[len(self.curve.derPrefix) :]
        if len(raw_pub_key) < self.curve.pubKeyBytes:
            raise ValueError("Unexpected public key format")

        return raw_pub_key[: self.curve.pubKeyBytes]

    def manual_verification(self, priv_path: Path):
        logging.info("Verification of private key")
        cmd = (self.openssl_path, "ec", "-in", priv_path, "-noout", "-check")
        subprocess.run(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, check=True)
        logging.info("Verification successful")


def pub_key_hash(algo: int, pub: bytes):
    hash = hashlib.sha256()
    algo_bytes = struct.pack("<I", algo)
    hash.update(algo_bytes)
    hash.update(pub)
    return hash.digest()


def generate_pair(
    ops: OpenSSLOperations, algo: int, priv_path: Path, pub_path: Path, password: str, load_existing: bool = False
):
    if load_existing:
        priv = ops.load_private_key(priv_path)
    else:
        if priv_path.is_file():
            raise FileExistsError(f"{priv_path} already exists, not overwriting")

        priv = ops.generate_private_key()

    pub = ops.get_public_key_raw(priv)
    ops.output_private_key(priv, priv_path, password)
    ops.output_public_key(priv, pub_path)
    return pub_key_hash(algo, pub)


def run(algo: int, priv_base: Path, pub_base: Path, base_password: str, load_existing: bool, verify: VerifyOptions):
    sel_curve = AVAILABLE_CURVES[algo]
    logging.info("Using curve %s", sel_curve.name)
    ops = OpenSSLOperations(sel_curve)
    table_hasher = hashlib.sha256()
    priv_base.mkdir(exist_ok=True)
    pub_base.mkdir(exist_ok=True)

    for i in range(8):
        priv_path = priv_base / f"privateKey{i:02}.pem"
        pub_path = pub_base / f"publicKey{i:02}.pem"
        pub_hash_path = pub_base / f"publicKeyHash{i:02}.bin"
        password = f"{base_password}{i:02}"

        logging.info("Generating %s + %s", priv_path.name, pub_path.name)
        pub_hash = generate_pair(ops, algo, priv_path, pub_path, password, load_existing)
        if (verify == VerifyOptions.FIRST and i == 0) or (verify == VerifyOptions.ALL):
            ops.manual_verification(priv_path)

        if load_existing and pub_hash_path.is_file():
            if pub_hash_path.read_bytes() != pub_hash:
                logging.error(f"Hash of {pub_path.name} is different from reference")

        pub_hash_path.write_bytes(pub_hash)
        table_hasher.update(pub_hash)

    hash_of_table_path = pub_base / "publicKeysHashHashes.bin"
    hash_of_table = table_hasher.digest()
    if load_existing and hash_of_table_path.is_file():
        if hash_of_table != hash_of_table_path.read_bytes():
            logging.error("Hash of table is different from reference")

    hash_of_table_path.write_bytes(hash_of_table)
    logging.info("Keys generated in %s", priv_base)
    logging.info("OTP root of trust generated in %s", hash_of_table_path)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Generate private/public key pairs and hashes for writing to OTP")

    ec_help = ", ".join(f"{k}: {v.name}" for k, v in AVAILABLE_CURVES.items())
    parser.add_argument(
        "--algo",
        type=int,
        required=True,
        choices=AVAILABLE_CURVES.keys(),
        help="Elliptic curve selection. Available elliptic curves: " + ec_help,
    )

    verify_choices = [x.name.lower() for x in VerifyOptions]
    parser.add_argument(
        "--verify",
        type=str,
        choices=verify_choices,
        default=VerifyOptions.FIRST.name.lower(),
        help="Manual key verification options",
    )
    parser.add_argument(
        "--base-password",
        type=str,
        help="Base password for encrypting private keys (if not given, it will be asked in interactive mode)",
    )
    parser.add_argument(
        "--load-existing", action="store_true", help="Load existing private keys instead of generating new ones"
    )
    parser.add_argument(
        "--private-path", type=Path, required=True, metavar="PATH", help="Output directory for secrets (private keys)"
    )
    parser.add_argument(
        "--public-path",
        type=Path,
        required=True,
        metavar="PATH",
        help="Output directory for non-secrets (public keys and hashes)",
    )

    args = parser.parse_args()
    return args


if __name__ == "__main__":
    args = parse_args()
    logging.basicConfig(format="%(levelname)s: %(message)s", level=logging.INFO)
    if args.base_password:
        base_password = args.base_pasword
    else:
        base_password = getpass.getpass("Base password:")

    run(
        algo=args.algo,
        priv_base=args.private_path,
        pub_base=args.public_path,
        verify=VerifyOptions[args.verify.upper()],
        base_password=base_password,
        load_existing=args.load_existing,
    )
