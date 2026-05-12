"""
crypto.py — AES-256-GCM encryption and decryption

CONCEPTS:
- AES-256-GCM: symmetric cipher with authentication. "Symmetric" means the
  same key encrypts and decrypts. GCM mode adds an authentication tag so any
  tampering (or a wrong password) causes decryption to fail with an exception,
  not silently produce garbage.

- Salt: random bytes mixed with the password before key derivation. Ensures
  two people using the same password still get different keys. Stored alongside
  the ciphertext so the decoder can reproduce the same key.

- PBKDF2: Password-Based Key Derivation Function. Stretches a short human
  password into a 32-byte cryptographic key using 600,000 rounds of HMAC-SHA256.
  The high iteration count makes brute-forcing extremely slow (~minutes per
  guess on modern hardware vs microseconds for a raw hash).

- Nonce: "Number used once" — a random 12-byte value required by GCM mode.
  Must never repeat for the same key. Since we derive a fresh key from a fresh
  salt each time, reuse is already impossible — but we generate a fresh nonce
  anyway as defense in depth.

BLOB FORMAT (bytes):
  [ salt: 16 ] [ nonce: 12 ] [ ciphertext: variable ] [ auth_tag: 16 ]
  The auth tag is automatically appended by GCM and stripped on decryption.
"""

import os
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
from cryptography.hazmat.primitives import hashes
from cryptography.exceptions import InvalidTag


# --- constants (byte lengths) ---
SALT_LEN  = 16   # 128-bit salt — enough entropy to make rainbow tables useless
NONCE_LEN = 12   # 96-bit nonce — GCM's recommended nonce size
KEY_LEN   = 32   # 256-bit AES key
KDF_ITERS = 600_000  # OWASP 2023 recommendation for PBKDF2-HMAC-SHA256


def _derive_key(password: str, salt: bytes) -> bytes:
    """
    Turn a human password + salt into a 32-byte AES key using PBKDF2.

    Why not just hash the password?  A raw SHA-256 hash takes ~1 microsecond.
    An attacker can try billions of passwords per second. PBKDF2 with 600k
    iterations takes ~200ms per attempt, reducing a GPU attack from billions
    of guesses/second to ~5 guesses/second.
    """
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=KEY_LEN,
        salt=salt,
        iterations=KDF_ITERS,
    )
    return kdf.derive(password.encode("utf-8"))


def encrypt(plaintext: str, password: str) -> bytes:
    """
    Encrypt a UTF-8 string with AES-256-GCM.

    Returns a single bytes object: salt + nonce + ciphertext+tag.
    Everything the decoder needs is in this blob — no separate files.
    """
    salt  = os.urandom(SALT_LEN)
    nonce = os.urandom(NONCE_LEN)
    key   = _derive_key(password, salt)

    aesgcm = AESGCM(key)
    # encrypt() returns ciphertext with the 16-byte auth tag appended
    ciphertext = aesgcm.encrypt(nonce, plaintext.encode("utf-8"), associated_data=None)

    return salt + nonce + ciphertext   # pack everything into one blob


def decrypt(blob: bytes, password: str) -> str:
    """
    Decrypt a blob produced by encrypt().

    Raises ValueError on wrong password or tampered data — the caller should
    catch this and show a generic "decryption failed" message (never reveal
    *why* it failed, that leaks information).
    """
    # Minimum valid blob = salt + nonce + at least 1 byte + 16-byte tag
    if len(blob) < SALT_LEN + NONCE_LEN + 17:
        raise ValueError("Blob too short — corrupted or not a stegachat image.")

    # Slice the blob back into its parts using the known fixed offsets
    salt       = blob[:SALT_LEN]
    nonce      = blob[SALT_LEN : SALT_LEN + NONCE_LEN]
    ciphertext = blob[SALT_LEN + NONCE_LEN:]          # includes the auth tag

    key = _derive_key(password, salt)
    aesgcm = AESGCM(key)

    try:
        plaintext_bytes = aesgcm.decrypt(nonce, ciphertext, associated_data=None)
    except InvalidTag:
        # InvalidTag is raised when the auth tag doesn't match — which happens
        # with a wrong password OR tampered ciphertext.  We collapse both into
        # one generic error so an attacker can't distinguish the two cases.
        raise ValueError("Decryption failed — wrong password or corrupted data.")

    return plaintext_bytes.decode("utf-8")