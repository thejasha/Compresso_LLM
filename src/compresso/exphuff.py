"""Fixed-table Huffman coding of float exponents (issue #12).

DFloat11 and ZipNN Huffman/entropy-code the exponent stream of a whole model or
tensor and keep sign + mantissa raw. Changes for independent 64 B lines:
  - Fixed tables per dtype and tensor kind, trained offline (scripts/train_exphuff.py),
    so no line depends on another.
  - A table keeps the n_symbols most common exponents plus an escape (followed by the
    raw exponent), which bounds table size and handles unseen exponents.
  - Code lengths are capped at max_len so a decoder can use one max_len-bit lookup.
  - Table size (table_bits) is per-table overhead, not charged to lines.
  - Raw fallback behind a 1-bit mode flag.

Layout: mode[1] code(exponent) x n (sign[1] mantissa[M]) x n
"""

import heapq
from dataclasses import dataclass, field

from compresso.bitstream import BitReader, BitWriter
from compresso.exphuff_tables import COUNTS


@dataclass(frozen=True)
class FloatFormat:
    name: str
    exp_bits: int
    man_bits: int

    @property
    def word_bits(self) -> int:
        return 1 + self.exp_bits + self.man_bits


BF16 = FloatFormat("bf16", 8, 7)
FP16 = FloatFormat("fp16", 5, 10)
FP32 = FloatFormat("fp32", 8, 23)
FORMATS = {f.name: f for f in (BF16, FP16, FP32)}

ESC = -1


def _code_lengths(counts: dict[int, int], max_len: int) -> dict[int, int]:
    """Huffman code lengths; counts are halved until no code is longer than max_len."""
    if len(counts) == 1:
        return {next(iter(counts)): 1}
    if len(counts) > 1 << max_len:
        raise ValueError(f"{len(counts)} symbols don't fit codes of {max_len} bits")
    weights = dict(counts)
    while True:
        heap = [(c, i, (s,)) for i, (s, c) in enumerate(sorted(weights.items()))]
        heapq.heapify(heap)
        depth = dict.fromkeys(weights, 0)
        tie = len(heap)
        while len(heap) > 1:
            c1, _, a = heapq.heappop(heap)
            c2, _, b = heapq.heappop(heap)
            for s in a + b:
                depth[s] += 1
            heapq.heappush(heap, (c1 + c2, tie, a + b))
            tie += 1
        if max(depth.values()) <= max_len:
            return depth
        weights = {s: c // 2 + 1 for s, c in weights.items()}


@dataclass(frozen=True)
class HuffTable:
    exp_bits: int
    codes: dict[int, tuple[int, int]] = field(hash=False)

    def __post_init__(self):
        object.__setattr__(self, "_by_code", {cn: s for s, cn in self.codes.items()})

    @classmethod
    def build(
        cls, counts: dict[int, int], exp_bits: int, n_symbols: int = 31, max_len: int = 12
    ) -> "HuffTable":
        ranked = sorted((c, -s) for s, c in counts.items() if c > 0)[::-1]
        kept = {-s: c for c, s in ranked[:n_symbols]}
        escaped = sum(c for c, _ in ranked[n_symbols:])
        lengths = _code_lengths(kept | {ESC: max(escaped, 1)}, max_len)

        codes, code, prev_len = {}, 0, 0
        for sym, n in sorted(lengths.items(), key=lambda kv: (kv[1], kv[0])):
            code <<= n - prev_len
            codes[sym] = (code, n)
            code += 1
            prev_len = n
        return cls(exp_bits, codes)

    @property
    def table_bits(self) -> int:
        len_bits = max(n for _, n in self.codes.values()).bit_length()
        return (len(self.codes) - 1) * self.exp_bits + len(self.codes) * len_bits

    def encode(self, w: BitWriter, exp: int) -> None:
        if exp in self.codes:
            code, n = self.codes[exp]
            w.write(code, n)
        else:
            code, n = self.codes[ESC]
            w.write(code, n)
            w.write(exp, self.exp_bits)

    def decode(self, r: BitReader) -> int:
        code, n = 0, 0
        while True:
            code = (code << 1) | r.read(1)
            n += 1
            sym = self._by_code.get((code, n))
            if sym is not None:
                return r.read(self.exp_bits) if sym == ESC else sym


def table_for(dtype: str = "bf16", kind: str = "all", **build_args) -> HuffTable:
    fmt = FORMATS[dtype]
    by_kind = COUNTS[dtype]
    counts = by_kind.get(kind, by_kind["all"])
    return HuffTable.build(counts, fmt.exp_bits, **build_args)


@dataclass(frozen=True)
class ExpHuffConfig:
    fmt: FloatFormat = BF16
    table: HuffTable = field(default_factory=table_for)
    line_bytes: int = 64
    byteorder: str = "little"

    def __post_init__(self):
        if self.fmt.word_bits % 8 or (self.line_bytes * 8) % self.fmt.word_bits:
            raise ValueError("line_bytes must hold a whole number of values")
        if self.table.exp_bits != self.fmt.exp_bits:
            raise ValueError("table was built for a different exponent width")
        if self.byteorder not in ("little", "big"):
            raise ValueError(f"byteorder must be 'little' or 'big', got {self.byteorder}")

    @property
    def n_values(self) -> int:
        return self.line_bytes * 8 // self.fmt.word_bits


def config_for(dtype: str = "bf16", kind: str = "all", **build_args) -> ExpHuffConfig:
    return ExpHuffConfig(fmt=FORMATS[dtype], table=table_for(dtype, kind, **build_args))


CONFIG = ExpHuffConfig()


def compress_line(line: bytes, cfg: ExpHuffConfig = CONFIG) -> tuple[bytes, int]:
    if len(line) != cfg.line_bytes:
        raise ValueError(f"expected {cfg.line_bytes} bytes, got {len(line)}")
    step = cfg.fmt.word_bits // 8
    E, M = cfg.fmt.exp_bits, cfg.fmt.man_bits
    words = [int.from_bytes(line[i : i + step], cfg.byteorder) for i in range(0, len(line), step)]

    w = BitWriter()
    w.write(0, 1)
    for v in words:
        cfg.table.encode(w, (v >> M) & ((1 << E) - 1))
    for v in words:
        w.write((v >> (E + M)) << M | (v & ((1 << M) - 1)), 1 + M)

    if w.bit_length - 1 >= cfg.line_bytes * 8:
        w = BitWriter()
        w.write(1, 1)
        w.write(int.from_bytes(line, "big"), cfg.line_bytes * 8)
    return w.to_bytes(), w.bit_length


def decompress_line(payload: bytes, size_bits: int, cfg: ExpHuffConfig = CONFIG) -> bytes:
    r = BitReader(payload, size_bits)
    if r.read(1):
        line = r.read(cfg.line_bytes * 8).to_bytes(cfg.line_bytes, "big")
    else:
        step = cfg.fmt.word_bits // 8
        E, M = cfg.fmt.exp_bits, cfg.fmt.man_bits
        exps = [cfg.table.decode(r) for _ in range(cfg.n_values)]
        line = b""
        for e in exps:
            sm = r.read(1 + M)
            v = (sm >> M) << (E + M) | e << M | (sm & ((1 << M) - 1))
            line += v.to_bytes(step, cfg.byteorder)
    if r.remaining:
        raise ValueError(f"{r.remaining} unused bits after decoding")
    return line
