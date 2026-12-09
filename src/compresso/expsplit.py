"""Exponent/mantissa split compression for float lines (issue #12).

Each value in a line is split into its sign, exponent and mantissa fields, and the
three fields are coded as separate streams. LLM tensors keep their exponents in a
narrow band while the mantissa bits look random, so only the exponent stream is
compressed hard.

Source idea: ZipNN (Hershcovitch et al., 2024) and DFloat11 (Zhang et al., 2025)
split bf16 weights into exponent and sign+mantissa streams and entropy-code the
exponents of a whole tensor. OUR CHOICE for 64 B lines:
  - No entropy coder and no state outside the line. The exponents are coded as either
    base + fixed-width delta (base = smallest exponent in the line) or a dictionary
    of the distinct exponents plus a fixed-width index per value, whichever is smaller.
    Both are a min/OR-reduce plus a shift in hardware.
  - The sign is not grouped with the exponent (the issue's first sketch). Signs of
    weights are close to random, and a mixed-sign line would double the exponent
    spread. The signs are one flag when they all match, else stored raw.
  - Mantissas are raw, except that low bits which are zero in every value of the line
    are dropped (one count per line). That catches zero lines, values cast up from a
    narrower type, and small-integer data.
  - A 1-bit mode flag in front; the line is stored raw if coding doesn't help, so a
    line never costs more than raw + 1 bit.

Stream layout (MSB-first, see bitstream.py):
  mode[1]                         1 = raw line follows
  exp_kind[1]                     0 = base+delta, 1 = dictionary
    base+delta: base[E] width[len(E)] delta[width] x n
    dictionary: (k-1)[len(n-1)] entry[E] x k index[ceil(log2 k)] x n
  same_sign[1]                    1 -> sign[1], 0 -> sign[1] x n
  tz[len(M)]                      low mantissa bits that are zero in every value
  mantissa[M - tz] x n
"""

from dataclasses import dataclass

from compresso.bitstream import BitReader, BitWriter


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


@dataclass(frozen=True)
class ExpSplitConfig:
    # Float layout of every value in the line. The issue's default is bf16, which is
    # what the LLM dumps hold. Lossless for any data; a wrong format only costs ratio.
    fmt: FloatFormat = BF16
    line_bytes: int = 64
    byteorder: str = "little"

    def __post_init__(self):
        if self.fmt.word_bits % 8 or (self.line_bytes * 8) % self.fmt.word_bits:
            raise ValueError("line_bytes must hold a whole number of values")
        if self.byteorder not in ("little", "big"):
            raise ValueError(f"byteorder must be 'little' or 'big', got {self.byteorder}")

    @property
    def n_values(self) -> int:
        return self.line_bytes * 8 // self.fmt.word_bits


CONFIG = ExpSplitConfig()


def _split(line: bytes, cfg: ExpSplitConfig) -> tuple[list[int], list[int], list[int]]:
    step = cfg.fmt.word_bits // 8
    e, m = cfg.fmt.exp_bits, cfg.fmt.man_bits
    words = [int.from_bytes(line[i : i + step], cfg.byteorder) for i in range(0, len(line), step)]
    signs = [w >> (e + m) for w in words]
    exps = [(w >> m) & ((1 << e) - 1) for w in words]
    mans = [w & ((1 << m) - 1) for w in words]
    return signs, exps, mans


def _join(signs: list[int], exps: list[int], mans: list[int], cfg: ExpSplitConfig) -> bytes:
    step = cfg.fmt.word_bits // 8
    e, m = cfg.fmt.exp_bits, cfg.fmt.man_bits
    return b"".join(
        ((s << (e + m)) | (x << m) | v).to_bytes(step, cfg.byteorder)
        for s, x, v in zip(signs, exps, mans)
    )


def _index_bits(k: int) -> int:
    return (k - 1).bit_length()


def _encode_exps(w: BitWriter, exps: list[int], cfg: ExpSplitConfig) -> None:
    E, n = cfg.fmt.exp_bits, len(exps)
    base = min(exps)
    width = (max(exps) - base).bit_length()
    delta_cost = E + E.bit_length() + n * width

    table = sorted(set(exps))
    k = len(table)
    dict_cost = (n - 1).bit_length() + k * E + n * _index_bits(k)

    if delta_cost <= dict_cost:
        w.write(0, 1)
        w.write(base, E)
        w.write(width, E.bit_length())
        for x in exps:
            w.write(x - base, width)
    else:
        w.write(1, 1)
        w.write(k - 1, (n - 1).bit_length())
        for x in table:
            w.write(x, E)
        pos = {x: i for i, x in enumerate(table)}
        for x in exps:
            w.write(pos[x], _index_bits(k))


def _decode_exps(r: BitReader, cfg: ExpSplitConfig) -> list[int]:
    E, n = cfg.fmt.exp_bits, cfg.n_values
    if r.read(1) == 0:
        base = r.read(E)
        width = r.read(E.bit_length())
        return [base + r.read(width) for _ in range(n)]
    k = r.read((n - 1).bit_length()) + 1
    table = [r.read(E) for _ in range(k)]
    return [table[r.read(_index_bits(k))] for _ in range(n)]


def _common_trailing_zeros(mans: list[int], man_bits: int) -> int:
    acc = 0
    for v in mans:
        acc |= v
    return man_bits if acc == 0 else (acc & -acc).bit_length() - 1


def _encode(w: BitWriter, line: bytes, cfg: ExpSplitConfig) -> None:
    signs, exps, mans = _split(line, cfg)
    _encode_exps(w, exps, cfg)

    if len(set(signs)) == 1:
        w.write(1, 1)
        w.write(signs[0], 1)
    else:
        w.write(0, 1)
        for s in signs:
            w.write(s, 1)

    M = cfg.fmt.man_bits
    tz = _common_trailing_zeros(mans, M)
    w.write(tz, M.bit_length())
    for v in mans:
        w.write(v >> tz, M - tz)


def compress_line(line: bytes, cfg: ExpSplitConfig = CONFIG) -> tuple[bytes, int]:
    """Compress one line. Returns (payload, size_bits)."""
    if len(line) != cfg.line_bytes:
        raise ValueError(f"expected {cfg.line_bytes} bytes, got {len(line)}")
    w = BitWriter()
    w.write(0, 1)
    _encode(w, line, cfg)
    if w.bit_length - 1 >= cfg.line_bytes * 8:
        w = BitWriter()
        w.write(1, 1)
        w.write(int.from_bytes(line, "big"), cfg.line_bytes * 8)
    return w.to_bytes(), w.bit_length


def decompress_line(payload: bytes, size_bits: int, cfg: ExpSplitConfig = CONFIG) -> bytes:
    """Inverse of compress_line (must use the same cfg). Returns the original line."""
    r = BitReader(payload, size_bits)
    n = cfg.n_values
    if r.read(1):
        line = r.read(cfg.line_bytes * 8).to_bytes(cfg.line_bytes, "big")
    else:
        exps = _decode_exps(r, cfg)
        signs = [r.read(1)] * n if r.read(1) else [r.read(1) for _ in range(n)]
        M = cfg.fmt.man_bits
        tz = r.read(M.bit_length())
        if tz > M:
            raise ValueError(f"mantissa shift {tz} > {M}")
        mans = [r.read(M - tz) << tz for _ in range(n)]
        line = _join(signs, exps, mans, cfg)
    if r.remaining:
        raise ValueError(f"{r.remaining} unused bits after decoding")
    return line
