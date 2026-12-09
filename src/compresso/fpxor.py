"""XOR-with-previous-value compression (issue #12).

Gorilla XORs each double with the previous one and stores the bits between the
leading and trailing zeros, reusing the previous zero window when they fit. FPC
predicts with FCM/DFCM hash tables instead. Changes for independent 64 B lines:
  - Gorilla's coding with the previous value as the only predictor. FPC's tables need
    thousands of values to train, and sharing them across lines breaks random access.
  - Field widths scale with the word: 4 + 4 bits for 16-bit words (Gorilla: 5 + 6).
    Length is stored minus one so a full-width XOR fits.
  - The window resets every line. Raw fallback behind a 1-bit mode flag.

Layout: mode[1] first[W], then per value
  0                               same as previous
  10 bits[W - lz - tz]            inside the previous window
  11 lz[F] (len-1)[F] bits[len]   new window
with W = word_bits, F = log2(W).
"""

from dataclasses import dataclass
from itertools import pairwise

from compresso.bitstream import BitReader, BitWriter


@dataclass(frozen=True)
class FPXorConfig:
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
    window = None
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
