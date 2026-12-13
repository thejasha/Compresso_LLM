"""Base-Delta-Immediate compression (Pekhimenko et al., PACT'12), as a baseline for BPC.

Design choices where the paper leaves room:
  - Two bases per line, as in the paper's BΔI: an implicit zero base plus one explicit
    base (the first value that doesn't fit as an immediate). One mask bit per value
    selects the base, and those bits are counted in size_bits, so sizes run a few bytes
    above the paper's single-base table.
  - Each line starts with a 4-bit encoding id.
  - Values are little-endian and deltas wrap modulo the value width.
"""

from dataclasses import dataclass

from compresso.bitstream import BitReader, BitWriter

ID_BITS = 4
ZEROS = 0
REPEAT8 = 1
UNCOMPRESSED = 15


@dataclass(frozen=True)
class BaseDelta:
    id: int
    base_bytes: int
    delta_bytes: int

    @property
    def name(self) -> str:
        return f"base{self.base_bytes}-d{self.delta_bytes}"


BASE_DELTAS = (
    BaseDelta(2, 8, 1),
    BaseDelta(3, 8, 2),
    BaseDelta(4, 8, 4),
    BaseDelta(5, 4, 1),
    BaseDelta(6, 4, 2),
    BaseDelta(7, 2, 1),
)
_BY_ID = {e.id: e for e in BASE_DELTAS}

NAMES = {ZEROS: "zeros", REPEAT8: "repeat8", UNCOMPRESSED: "uncompressed"} | {
    e.id: e.name for e in BASE_DELTAS
}


def _values(line: bytes, nbytes: int) -> list[int]:
    return [int.from_bytes(line[i : i + nbytes], "little") for i in range(0, len(line), nbytes)]


def _to_signed(v: int, bits: int) -> int:
    return v - (1 << bits) if v >> (bits - 1) else v


def _fits(v: int, width_bits: int, delta_bits: int) -> bool:
    s = _to_signed(v, width_bits)
    return -(1 << (delta_bits - 1)) <= s < (1 << (delta_bits - 1))


def _try_base_delta(w: BitWriter, line: bytes, enc: BaseDelta) -> bool:
    vbits, dbits = enc.base_bytes * 8, enc.delta_bytes * 8
    mask = (1 << vbits) - 1
    values = _values(line, enc.base_bytes)
    base = next((v for v in values if not _fits(v, vbits, dbits)), 0)

    fields = []
    for v in values:
        if _fits(v, vbits, dbits):
            fields.append((0, v))
        else:
            d = (v - base) & mask
            if not _fits(d, vbits, dbits):
                return False
            fields.append((1, d))

    w.write(base, vbits)
    for m, d in fields:
        w.write(m, 1)
        w.write(d, dbits)
    return True


def _encodings(line: bytes):
    if not any(line):
        w = BitWriter()
        w.write(ZEROS, ID_BITS)
        yield w
        return

    if len(line) % 8 == 0 and len(set(_values(line, 8))) == 1:
        w = BitWriter()
        w.write(REPEAT8, ID_BITS)
        w.write(_values(line, 8)[0], 64)
        yield w

    for enc in BASE_DELTAS:
        if len(line) % enc.base_bytes:
            continue
        w = BitWriter()
        w.write(enc.id, ID_BITS)
        if _try_base_delta(w, line, enc):
            yield w

    w = BitWriter()
    w.write(UNCOMPRESSED, ID_BITS)
    w.write(int.from_bytes(line, "big"), len(line) * 8)
    yield w


def compress_line(line: bytes) -> tuple[bytes, int]:
    if not line:
        raise ValueError("empty line")
    best = min(_encodings(line), key=lambda w: w.bit_length)
    return best.to_bytes(), best.bit_length


def encoding_of(payload: bytes, size_bits: int) -> str:
    return NAMES[BitReader(payload, size_bits).read(ID_BITS)]


def decompress_line(payload: bytes, size_bits: int, line_bytes: int = 64) -> bytes:
    r = BitReader(payload, size_bits)
    enc_id = r.read(ID_BITS)

    if enc_id == ZEROS:
        line = bytes(line_bytes)
    elif enc_id == REPEAT8:
        line = r.read(64).to_bytes(8, "little") * (line_bytes // 8)
    elif enc_id == UNCOMPRESSED:
        line = r.read(line_bytes * 8).to_bytes(line_bytes, "big")
    elif enc_id in _BY_ID:
        enc = _BY_ID[enc_id]
        vbits, dbits = enc.base_bytes * 8, enc.delta_bytes * 8
        mask = (1 << vbits) - 1
        base = r.read(vbits)
        out = []
        for _ in range(line_bytes // enc.base_bytes):
            m = r.read(1)
            d = _to_signed(r.read(dbits), dbits)
            out.append(((base if m else 0) + d) & mask)
        line = b"".join(v.to_bytes(enc.base_bytes, "little") for v in out)
    else:
        raise ValueError(f"unknown BDI encoding id {enc_id}")

    if r.remaining:
        raise ValueError(f"{r.remaining} unused bits after decoding")
    return line
