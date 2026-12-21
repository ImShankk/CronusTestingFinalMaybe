"""QR codes, for pairing a phone: point the iPhone camera at the screen.

A small, dependency-free encoder: byte mode, error correction level M,
versions 1 to 10 (up to 213 bytes, plenty for a link). It follows the
reference design by Project Nayuki (MIT licence): the same tables, layout
and Reed-Solomon arithmetic, cut down to what a pairing link needs.

  matrix(text)   -> list of rows of bools (True = dark), no quiet zone
  svg(text)      -> an SVG image with the standard 4-module quiet zone
  terminal(text) -> the code drawn with half-block characters
"""
from __future__ import annotations

# error correction level M, indexed by version (index 0 unused)
_ECC_PER_BLOCK = (-1, 10, 16, 26, 18, 24, 16, 18, 22, 22, 26)
_NUM_BLOCKS = (-1, 1, 1, 1, 2, 2, 4, 4, 4, 5, 5)
_FORMAT_M = 0                      # level M's two format bits are 00
MAX_VERSION = 10


def _raw_modules(ver: int) -> int:
    """Data modules in a symbol once the function patterns are taken out."""
    n = (16 * ver + 128) * ver + 64
    if ver >= 2:
        align = ver // 7 + 2
        n -= (25 * align - 10) * align - 55
        if ver >= 7:
            n -= 36
    return n


def _data_codewords(ver: int) -> int:
    return _raw_modules(ver) // 8 - _ECC_PER_BLOCK[ver] * _NUM_BLOCKS[ver]


def _gf_mul(x: int, y: int) -> int:
    z = 0
    for i in reversed(range(8)):
        z = (z << 1) ^ ((z >> 7) * 0x11D)
        z ^= ((y >> i) & 1) * x
    return z


def _rs_divisor(degree: int) -> list[int]:
    result = [0] * (degree - 1) + [1]
    root = 1
    for _ in range(degree):
        for j in range(degree):
            result[j] = _gf_mul(result[j], root)
            if j + 1 < degree:
                result[j] ^= result[j + 1]
        root = _gf_mul(root, 0x02)
    return result


def rs_remainder(data: list[int], divisor: list[int]) -> list[int]:
    result = [0] * len(divisor)
    for b in data:
        factor = b ^ result.pop(0)
        result.append(0)
        for i, coef in enumerate(divisor):
            result[i] ^= _gf_mul(coef, factor)
    return result


def alignment_positions(ver: int) -> list[int]:
    if ver == 1:
        return []
    size = ver * 4 + 17
    align = ver // 7 + 2
    step = (ver * 8 + align * 3 + 5) // (align * 4 - 4) * 2
    return list(reversed([size - 7 - i * step for i in range(align - 1)] + [6]))


def format_bits(mask: int) -> int:
    data = _FORMAT_M << 3 | mask
    rem = data
    for _ in range(10):
        rem = (rem << 1) ^ ((rem >> 9) * 0x537)
    return (data << 10 | rem) ^ 0x5412


def version_bits(ver: int) -> int:
    rem = ver
    for _ in range(12):
        rem = (rem << 1) ^ ((rem >> 11) * 0x1F25)
    return ver << 12 | rem


MASKS = (
    lambda x, y: (x + y) % 2,
    lambda x, y: y % 2,
    lambda x, y: x % 3,
    lambda x, y: (x + y) % 3,
    lambda x, y: (x // 3 + y // 2) % 2,
    lambda x, y: x * y % 2 + x * y % 3,
    lambda x, y: (x * y % 2 + x * y % 3) % 2,
    lambda x, y: ((x + y) % 2 + x * y % 3) % 2,
)


class _Symbol:
    def __init__(self, ver: int):
        self.ver = ver
        self.size = ver * 4 + 17
        self.dark = [[False] * self.size for _ in range(self.size)]
        self.fixed = [[False] * self.size for _ in range(self.size)]

    def put(self, x: int, y: int, dark: bool) -> None:
        self.dark[y][x] = dark
        self.fixed[y][x] = True

    def function_patterns(self) -> None:
        s = self.size
        for i in range(s):                                    # timing
            self.put(6, i, i % 2 == 0)
            self.put(i, 6, i % 2 == 0)
        for cx, cy in ((3, 3), (s - 4, 3), (3, s - 4)):       # finders and separators
            for dy in range(-4, 5):
                for dx in range(-4, 5):
                    x, y = cx + dx, cy + dy
                    if 0 <= x < s and 0 <= y < s:
                        self.put(x, y, max(abs(dx), abs(dy)) not in (2, 4))
        pos = alignment_positions(self.ver)
        last = len(pos) - 1
        for i, a in enumerate(pos):
            for j, b in enumerate(pos):
                if (i, j) in ((0, 0), (0, last), (last, 0)):
                    continue                                  # these overlap a finder
                for dy in range(-2, 3):
                    for dx in range(-2, 3):
                        self.put(a + dx, b + dy, max(abs(dx), abs(dy)) != 1)
        self.draw_format(0)                                   # reserves the area
        if self.ver >= 7:
            bits = version_bits(self.ver)
            for i in range(18):
                bit = (bits >> i) & 1 == 1
                a, b = s - 11 + i % 3, i // 3
                self.put(a, b, bit)
                self.put(b, a, bit)

    def draw_format(self, mask: int) -> None:
        bits = format_bits(mask)
        bit = lambda i: (bits >> i) & 1 == 1          # noqa: E731
        s = self.size
        for i in range(6):
            self.put(8, i, bit(i))
        self.put(8, 7, bit(6))
        self.put(8, 8, bit(7))
        self.put(7, 8, bit(8))
        for i in range(9, 15):
            self.put(14 - i, 8, bit(i))
        for i in range(8):
            self.put(s - 1 - i, 8, bit(i))
        for i in range(8, 15):
            self.put(8, s - 15 + i, bit(i))
        self.put(8, s - 8, True)                      # the dark module

    def draw_codewords(self, data: list[int]) -> None:
        s, i = self.size, 0
        for right in range(s - 1, 0, -2):
            if right <= 6:
                right -= 1                            # skip the vertical timing column
            for vert in range(s):
                for j in range(2):
                    x = right - j
                    upward = (right + 1) & 2 == 0
                    y = s - 1 - vert if upward else vert
                    if not self.fixed[y][x] and i < len(data) * 8:
                        self.dark[y][x] = (data[i >> 3] >> (7 - (i & 7))) & 1 == 1
                        i += 1

    def apply_mask(self, mask: int) -> None:
        f = MASKS[mask]
        for y in range(self.size):
            for x in range(self.size):
                if not self.fixed[y][x] and f(x, y) == 0:
                    self.dark[y][x] = not self.dark[y][x]


def interleave(data: list[int], ver: int) -> list[int]:
    """Split into blocks, add each block's error correction, interleave."""
    nblocks, ecclen = _NUM_BLOCKS[ver], _ECC_PER_BLOCK[ver]
    raw = _raw_modules(ver) // 8
    nshort = nblocks - raw % nblocks
    shortlen = raw // nblocks
    div = _rs_divisor(ecclen)
    blocks, k = [], 0
    for i in range(nblocks):
        dat = data[k:k + shortlen - ecclen + (0 if i < nshort else 1)]
        k += len(dat)
        ecc = rs_remainder(dat, div)
        if i < nshort:
            dat = dat + [0]                           # a placeholder, skipped below
        blocks.append(dat + ecc)
    out = []
    for i in range(len(blocks[0])):
        for j, blk in enumerate(blocks):
            if i != shortlen - ecclen or j >= nshort:
                out.append(blk[i])
    return out


def _penalty(dark: list[list[bool]]) -> int:
    """The standard score for a mask: long runs, 2x2 blocks, finder-like
    patterns and an uneven dark/light balance all cost points."""
    n = len(dark)
    score = 0
    lines = [row for row in dark] + [[dark[y][x] for y in range(n)] for x in range(n)]
    for line in lines:
        run, prev = 0, None
        for v in line:
            if v == prev:
                run += 1
            else:
                if run >= 5:
                    score += run - 2
                run, prev = 1, v
        if run >= 5:
            score += run - 2
        bits = "".join("1" if v else "0" for v in line)
        for pat in ("10111010000", "00001011101"):
            start = bits.find(pat)
            while start != -1:
                score += 40
                start = bits.find(pat, start + 1)
    for y in range(n - 1):
        for x in range(n - 1):
            if dark[y][x] == dark[y][x + 1] == dark[y + 1][x] == dark[y + 1][x + 1]:
                score += 3
    total = sum(v for row in dark for v in row)
    k = (abs(total * 20 - n * n * 10) + n * n - 1) // (n * n) - 1
    return score + max(k, 0) * 10


def matrix(text: str) -> list[list[bool]]:
    data = text.encode("utf-8")
    for ver in range(1, MAX_VERSION + 1):
        cc_bits = 8 if ver <= 9 else 16
        capacity = _data_codewords(ver) * 8
        if 4 + cc_bits + 8 * len(data) <= capacity:
            break
    else:
        raise ValueError(f"too long for a QR code here ({len(data)} bytes)")
    bits: list[int] = []
    put = lambda val, n: bits.extend((val >> i) & 1 for i in reversed(range(n)))   # noqa: E731
    put(0b0100, 4)                                    # byte mode
    put(len(data), cc_bits)
    for b in data:
        put(b, 8)
    put(0, min(4, capacity - len(bits)))              # terminator
    put(0, -len(bits) % 8)
    words = [int("".join(map(str, bits[i:i + 8])), 2) for i in range(0, len(bits), 8)]
    pad = 0xEC
    while len(words) < _data_codewords(ver):
        words.append(pad)
        pad ^= 0xEC ^ 0x11
    codewords = interleave(words, ver)
    best = None
    for mask in range(8):
        sym = _Symbol(ver)
        sym.function_patterns()
        sym.draw_codewords(codewords)
        sym.apply_mask(mask)
        sym.draw_format(mask)
        p = _penalty(sym.dark)
        if best is None or p < best[0]:
            best = (p, sym)
    return best[1].dark


def svg(text: str, module: int = 8, border: int = 4) -> str:
    m = matrix(text)
    n = len(m) + border * 2
    path = "".join(f"M{x + border},{y + border}h1v1h-1z"
                   for y, row in enumerate(m) for x, v in enumerate(row) if v)
    px = n * module
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {n} {n}" width="{px}" height="{px}" '
            f'shape-rendering="crispEdges"><rect width="100%" height="100%" fill="#fff"/>'
            f'<path d="{path}" fill="#000"/></svg>')


def terminal(text: str, border: int = 2) -> str:
    """Two rows per line with half blocks; dark modules print as spaces on a
    light background so it scans on a dark terminal too."""
    m = matrix(text)
    n = len(m)
    get = lambda x, y: 0 <= x < n and 0 <= y < n and m[y][x]     # noqa: E731
    lines = []
    for y in range(-border, n + border, 2):
        row = ""
        for x in range(-border, n + border):
            top, bottom = get(x, y), get(x, y + 1)
            row += {(False, False): "\u2588", (True, True): " ",
                    (True, False): "\u2584", (False, True): "\u2580"}[(top, bottom)]
        lines.append(row)
    return "\n".join(lines)
