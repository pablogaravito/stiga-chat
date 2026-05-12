"""
stego.py — LSB steganography with password-seeded bit scattering

CONCEPTS:

LSB (Least Significant Bit) substitution:
  Each pixel channel (R, G, B) is an 8-bit integer 0-255. The LSB contributes
  only ±1 to the color value — completely imperceptible to the human eye.
  We overwrite that bit with one bit of our payload.

Password-seeded scattering:
  Instead of writing bits into pixels 0, 1, 2, 3... (sequential, detectable),
  we seed Python's random module with a hash of the password to generate a
  shuffled list of (pixel_index, channel) pairs. Bits are written in that
  shuffled order. Without the password you don't know where to look.

Header:
  The first 32 bits embedded encode the payload length in bytes (big-endian
  unsigned int). The decoder reads the header first, learns how many bytes
  follow, then reads exactly that many bits. This means we don't need any
  end-of-message sentinel or padding.

Capacity:
  A W×H image has W*H*3 usable LSBs (one per R, G, B channel per pixel).
  A 800×600 image = 1,440,000 bits = 180,000 bytes = ~175 KB.
  Encrypted text messages are typically <1 KB, so capacity is never an issue.

Channel distribution:
  We scatter across all three channels (R, G, B) of each pixel independently.
  This spreads modifications more thinly across the image, reducing any
  statistical signature even further.
"""

import hashlib
import random
from PIL import Image


# Header is always 32 bits (4 bytes), encoding payload length as big-endian uint32.
# This supports payloads up to 2^32 - 1 bytes (~4 GB) — massively overkill.
HEADER_BITS = 32


def _seeded_positions(width: int, height: int, password: str) -> list[tuple[int, int, int]]:
    """
    Build a shuffled list of (row, col, channel) positions using the password
    as a seed.

    Why SHA-256 instead of using the password string directly as the seed?
    Python's random.seed() accepts strings but hashes them internally with a
    non-cryptographic function. Using SHA-256 ourselves gives us a proper
    256-bit seed with no collisions for similar passwords, and makes the
    seeding step explicit and auditable.

    Returns a list long enough to cover header + the maximum possible payload.
    """
    # Derive a deterministic integer seed from the password
    digest = hashlib.sha256(password.encode("utf-8")).digest()
    seed   = int.from_bytes(digest, byteorder="big")

    # Build the full list of all available positions
    positions = [
        (r, c, ch)
        for r  in range(height)
        for c  in range(width)
        for ch in range(3)        # 0=R, 1=G, 2=B
    ]

    # Shuffle deterministically — same password always yields same order
    rng = random.Random(seed)
    rng.shuffle(positions)
    return positions


def _int_to_bits(value: int, length: int) -> list[int]:
    """
    Convert an integer to a list of bits, MSB first, padded to `length` bits.

    Example: _int_to_bits(5, 8) → [0, 0, 0, 0, 0, 1, 0, 1]

    We always work MSB-first (most significant bit first) so the bit stream
    matches natural big-endian byte order. This makes debugging straightforward:
    the first bits out are always the high bits of the first byte.
    """
    return [(value >> (length - 1 - i)) & 1 for i in range(length)]


def _bytes_to_bits(data: bytes) -> list[int]:
    """
    Convert a bytes object to a flat list of bits, MSB first per byte.

    Example: b'\\x41' (ASCII 'A' = 65 = 0b01000001) → [0,1,0,0,0,0,0,1]
    """
    bits = []
    for byte in data:
        bits.extend(_int_to_bits(byte, 8))
    return bits


def _bits_to_bytes(bits: list[int]) -> bytes:
    """
    Inverse of _bytes_to_bits. Groups bits into bytes and converts to bytes.

    If len(bits) is not a multiple of 8, extra bits are silently ignored —
    this shouldn't happen in practice since we read exactly header_bytes * 8
    bits during decoding.
    """
    result = []
    for i in range(0, len(bits) - 7, 8):
        byte = 0
        for j in range(8):
            byte = (byte << 1) | bits[i + j]
        result.append(byte)
    return bytes(result)


def embed(image: Image.Image, payload: bytes, password: str) -> Image.Image:
    """
    Embed `payload` bytes into `image` using LSB steganography.

    The image is not modified in-place — a copy is returned. The original
    image passed in is never mutated.

    Raises ValueError if the image is too small to hold the payload.
    """
    pixels = list(image.getdata())   # list of (R, G, B) tuples
    width, height = image.size
    capacity_bits = width * height * 3

    # Build the bit stream: 32-bit header (payload length) + payload bits
    header_bits  = _int_to_bits(len(payload), HEADER_BITS)
    payload_bits = _bytes_to_bits(payload)
    all_bits     = header_bits + payload_bits

    if len(all_bits) > capacity_bits:
        raise ValueError(
            f"Payload too large: need {len(all_bits)} bits, "
            f"image only holds {capacity_bits} bits."
        )

    # Get the shuffled write positions for this password
    positions = _seeded_positions(width, height, password)

    # Convert pixel list to a mutable list-of-lists for easy editing
    # pixels[i] is a tuple (R, G, B); we need to mutate individual channels
    px = [list(p) for p in pixels]

    for i, bit in enumerate(all_bits):
        row, col, ch = positions[i]
        pixel_index  = row * width + col

        # Clear the LSB with bitwise AND, then set it to our bit with OR.
        # Example: channel value 200 = 0b11001000
        #   clear LSB: 200 & 0b11111110 = 200 & 254 = 200  (was already 0)
        #   set bit:   200 | 1          = 201
        # Example: channel value 201 = 0b11001001
        #   clear LSB: 201 & 254 = 200
        #   set bit 0: 200 | 0   = 200
        px[pixel_index][ch] = (px[pixel_index][ch] & 0xFE) | bit

    # Rebuild the Image from our modified pixel data
    out = Image.new("RGB", image.size)
    out.putdata([tuple(p) for p in px])
    return out


def extract(image: Image.Image, password: str) -> bytes:
    """
    Extract a payload from an image previously processed by embed().

    1. Read the first HEADER_BITS bits → decode payload length N
    2. Read the next N*8 bits → decode payload bytes
    3. Return the payload bytes

    Raises ValueError if the header is malformed (e.g. claims a payload
    larger than the image could possibly hold).
    """
    pixels = list(image.getdata())
    width, height = image.size
    capacity_bits = width * height * 3

    positions = _seeded_positions(width, height, password)

    def read_bits(count: int, offset: int) -> list[int]:
        """Read `count` LSBs starting from position `offset` in the shuffled list."""
        bits = []
        for i in range(offset, offset + count):
            row, col, ch = positions[i]
            pixel_index  = row * width + col
            # Extract the LSB with bitwise AND against 1
            bits.append(pixels[pixel_index][ch] & 1)
        return bits

    # Step 1: read the 32-bit header to learn payload length
    header_bits   = read_bits(HEADER_BITS, offset=0)
    payload_length = 0
    for bit in header_bits:
        # Reconstruct the integer MSB-first: shift left and OR each bit in
        payload_length = (payload_length << 1) | bit

    # Sanity check: payload length must be physically possible
    max_payload_bytes = (capacity_bits - HEADER_BITS) // 8
    if payload_length == 0 or payload_length > max_payload_bytes:
        raise ValueError(
            "No valid message found — wrong password or image not encoded."
        )

    # Step 2: read exactly payload_length * 8 bits after the header
    payload_bits  = read_bits(payload_length * 8, offset=HEADER_BITS)
    return _bits_to_bytes(payload_bits)