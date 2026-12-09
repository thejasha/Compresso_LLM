"""XOR-with-previous-value compression for float lines (issue #12).

Source papers:
  - Gorilla (Pelkonen et al., VLDB'15) XORs each 64-bit double with the one before it.
    A zero XOR is one '0' bit. Otherwise it stores the XOR's meaningful bits (between
    the leading and trailing zeros), reusing the previous leading/trailing zero window
    when the new bits fit inside it, else writing a new 5-bit leading-zero count and
    6-bit length.
  - FPC (Burtscher & Ratanaworabhan, DCC'07 / IEEE TC'09) predicts each double with two
    hash-table predictors (FCM and DFCM), XORs it with the closer prediction and stores
    a leading-zero-byte count plus the remaining bytes.

OUR CHOICE for 64 B lines:
  - Gorilla's bit-level coding, with the previous value as the only predictor. FPC's
    FCM/DFCM tables learn across thousands of values; a line has 32, and keeping the
    tables between lines would break random access to a line.
  - 16-bit words by default (bf16/fp16). The leading-zero and length fields shrink to
    log2(word_bits) bits each (4 + 4 for 16-bit words, Gorilla's 5 + 6 for 64-bit).
    Lengths are stored minus one, so a full-width XOR still fits.
  - The window state starts empty in every line, so the first non-zero XOR always
    writes a new window.
  - A 1-bit mode flag in front; the line is stored raw if coding doesn't help, so a
    line never costs more than raw + 1 bit.

Compared with BPC: BPC subtracts neighbours and then XORs bit-planes, so it finds
bits that are equal across the whole line. This XORs value pairs and only removes
leading and trailing zeros of each pair, so a sign flip or a carry into the exponent
between two neighbours costs a full-width XOR.

Stream layout (MSB-first, see bitstream.py):
  mode[1]                          1 = raw line follows
  first[W]
  per later value:  0                              same as previous
                    1 0 bits[W - lz - tz]          fits the previous window
                    1 1 lz[F] (len-1)[F] bits[len] new window
  with W = word_bits and F = log2(W).
"""

from dataclasses import dataclass
from itertools import pairwise

from compresso.bitstream import BitReader, BitWriter


@dataclass(frozen=True)
class FPXorConfig:
    # Width of each value. 16 for bf16/fp16 (the LLM dumps), 32 for fp32, 64 for the
    # doubles Gorilla and FPC were designed for.
    word_bits: int = 16
    line_bytes: int = 64
    byteorder: str = "little"

    def __post_init__(self):
        if self.word_bits not in (8, 16, 32, 64):
            raise ValueError(f"word_bits must be 8/16/32/64, got {self.word_bits}")
        if (self.line_bytes * 8) % self.word_bits:
            raise ValueError("line_bytes must hold a whole number of words")
        if self.byteorder not in ("little", "big"):
            raise ValueError(f"byteorder must be 'little' or 'big', got {self.byteorder}")

    @property
    def field_bits(self) -> int:
        return (self.word_bits - 1).bit_length()


CONFIG = FPXorConfig()


def _words(line: bytes, cfg: FPXorConfig) -> list[int]:
    step = cfg.word_bits // 8
    return [int.from_bytes(line[i : i + step], cfg.byteorder) for i in range(0, len(line), step)]


def _encode(w: BitWriter, words: list[int], cfg: FPXorConfig) -> None:
    W, F = cfg.word_bits, cfg.field_bits
    w.write(words[0], W)
    window = None  # (leading zeros, trailing zeros) of the last new window
    for prev, v in pairwise(words):
        x = prev ^ v
        if x == 0:
            w.write(0, 1)
            continue
        lz = W - x.bit_length()
        tz = (x & -x).bit_length() - 1
        if window and lz >= window[0] and tz >= window[1]:
            w.write(0b10, 2)
            w.write(x >> window[1], W - window[0] - window[1])
        else:
            n = W - lz - tz
            w.write(0b11, 2)
            w.write(lz, F)
            w.write(n - 1, F)
            w.write(x >> tz, n)
            window = (lz, tz)


def _decode(r: BitReader, n_words: int, cfg: FPXorConfig) -> list[int]:
    W, F = cfg.word_bits, cfg.field_bits
    words = [r.read(W)]
    window = None
    for _ in range(n_words - 1):
        x = 0
        if r.read(1):
            if r.read(1):
                lz = r.read(F)
                n = r.read(F) + 1
                if lz + n > W:
                    raise ValueError(f"window of {lz} + {n} bits does not fit {W}-bit words")
                window = (lz, W - lz - n)
            elif window is None:
                raise ValueError("window reused before one was set")
            lz, tz = window
            x = r.read(W - lz - tz) << tz
        words.append(words[-1] ^ x)
    return words


def compress_line(line: bytes, cfg: FPXorConfig = CONFIG) -> tuple[bytes, int]:
    """Compress one line. Returns (payload, size_bits)."""
    if len(line) != cfg.line_bytes:
        raise ValueError(f"expected {cfg.line_bytes} bytes, got {len(line)}")
    w = BitWriter()
    w.write(0, 1)
    _encode(w, _words(line, cfg), cfg)
    if w.bit_length - 1 >= cfg.line_bytes * 8:
        w = BitWriter()
        w.write(1, 1)
        w.write(int.from_bytes(line, "big"), cfg.line_bytes * 8)
    return w.to_bytes(), w.bit_length


def decompress_line(payload: bytes, size_bits: int, cfg: FPXorConfig = CONFIG) -> bytes:
    """Inverse of compress_line (must use the same cfg). Returns the original line."""
    r = BitReader(payload, size_bits)
    if r.read(1):
        line = r.read(cfg.line_bytes * 8).to_bytes(cfg.line_bytes, "big")
    else:
        step = cfg.word_bits // 8
        words = _decode(r, cfg.line_bytes // step, cfg)
        line = b"".join(v.to_bytes(step, cfg.byteorder) for v in words)
    if r.remaining:
        raise ValueError(f"{r.remaining} unused bits after decoding")
    return line
