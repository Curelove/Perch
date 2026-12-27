"""Pure-Python zero-dependency QR Code (ISO/IEC 18004, Byte Mode, ECC-L) SVG encoder.

Used exclusively to render official passport.bilibili.com login QR URLs locally
without requiring any third-party pip packages (works on 11 MB embedded Python).
"""

from __future__ import annotations

import base64

# Version capacities (total_codewords, ec_per_block, num_blocks_g1, data_cw_g1, num_blocks_g2, data_cw_g2)
# Level L (7% recovery), versions 1..12 (covers up to 367 UTF-8 bytes — Bilibili QR URLs are ~95-140 bytes).
_ECC_L_TABLE: dict[int, tuple[int, int, int, int, int, int]] = {
    1: (26, 7, 1, 19, 0, 0),
    2: (44, 10, 1, 34, 0, 0),
    3: (70, 15, 1, 55, 0, 0),
    4: (100, 20, 1, 80, 0, 0),
    5: (134, 26, 1, 108, 0, 0),
    6: (172, 18, 2, 68, 0, 0),
    7: (196, 20, 2, 78, 0, 0),
    8: (242, 24, 2, 97, 0, 0),
    9: (292, 30, 2, 116, 0, 0),
    10: (346, 18, 2, 68, 2, 69),
    11: (404, 20, 4, 81, 0, 0),
    12: (466, 24, 2, 92, 2, 93),
}

_ALIGN_POSITIONS: dict[int, list[int]] = {
    1: [],
    2: [6, 18],
    3: [6, 22],
    4: [6, 26],
    5: [6, 30],
    6: [6, 34],
    7: [6, 22, 38],
    8: [6, 24, 42],
    9: [6, 26, 46],
    10: [6, 28, 50],
    11: [6, 30, 54],
    12: [6, 32, 58],
}

# GF(256) with primitive polynomial 0x11d
_GF_EXP = [0] * 512
_GF_LOG = [0] * 256
_x = 1
for _i in range(255):
    _GF_EXP[_i] = _x
    _GF_LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _GF_EXP[_i] = _GF_EXP[_i - 255]


def _gf_mul(a: int, b: int) -> int:
    if a == 0 or b == 0:
        return 0
    return _GF_EXP[_GF_LOG[a] + _GF_LOG[b]]


def _rs_generator(degree: int) -> list[int]:
    poly = [1]
    for i in range(degree):
        nxt = [0] * (len(poly) + 1)
        root = _GF_EXP[i]
        for j, coef in enumerate(poly):
            nxt[j] ^= coef
            nxt[j + 1] ^= _gf_mul(coef, root)
        poly = nxt
    return poly


def _rs_remainder(data: list[int], degree: int) -> list[int]:
    gen = _rs_generator(degree)
    rem = list(data) + [0] * degree
    for i in range(len(data)):
        factor = rem[i]
        if factor != 0:
            for j in range(1, len(gen)):
                rem[i + j] ^= _gf_mul(gen[j], factor)
    return rem[len(data):]


def _format_bits(ecc_bits: int, mask: int) -> int:
    data = (ecc_bits << 3) | mask
    rem = data
    for _ in range(10):
        rem = (rem << 1) ^ ((rem >> 9) * 0x537)
    bits = ((data << 10) | rem) ^ 0x5412
    return bits


def _version_bits(version: int) -> int:
    rem = version
    for _ in range(12):
        rem = (rem << 1) ^ ((rem >> 11) * 0x1F25)
    return (version << 12) | rem


def encode_qr_matrix(text: str) -> list[list[bool]]:
    raw = text.encode("utf-8")
    # Pick smallest version (1..12) that fits byte mode
    version = 0
    for v in range(1, 13):
        _, _, n1, d1, n2, d2 = _ECC_L_TABLE[v]
        data_cap = n1 * d1 + n2 * d2
        cc_bits = 8 if v < 10 else 16
        total_bits = 4 + cc_bits + len(raw) * 8
        if (total_bits + 7) // 8 <= data_cap:
            version = v
            break
    if not version:
        raise ValueError("QR payload too long")

    _, ec_cw, n1, d1, n2, d2 = _ECC_L_TABLE[version]
    data_cap = n1 * d1 + n2 * d2

    # Build bit stream: Byte mode (0100) + length + payload + terminator + pad bytes
    bits: list[int] = []

    def push_bits(val: int, length: int) -> None:
        for shift in range(length - 1, -1, -1):
            bits.append((val >> shift) & 1)

    push_bits(0b0100, 4)
    push_bits(len(raw), 8 if version < 10 else 16)
    for b in raw:
        push_bits(b, 8)
    term = min(4, data_cap * 8 - len(bits))
    push_bits(0, term)
    while len(bits) % 8 != 0:
        bits.append(0)

    data_bytes = []
    for i in range(0, len(bits), 8):
        byte_val = 0
        for b in bits[i : i + 8]:
            byte_val = (byte_val << 1) | b
        data_bytes.append(byte_val)

    pad_cycle = (0xEC, 0x11)
    pi = 0
    while len(data_bytes) < data_cap:
        data_bytes.append(pad_cycle[pi % 2])
        pi += 1

    # Split into blocks and compute RS ECC
    data_blocks: list[list[int]] = []
    ec_blocks: list[list[int]] = []
    offset = 0
    for count, size in ((n1, d1), (n2, d2)):
        for _ in range(count):
            blk = data_bytes[offset : offset + size]
            offset += size
            data_blocks.append(blk)
            ec_blocks.append(_rs_remainder(blk, ec_cw))

    # Interleave codewords
    codewords: list[int] = []
    max_d = max(len(b) for b in data_blocks)
    for i in range(max_d):
        for blk in data_blocks:
            if i < len(blk):
                codewords.append(blk[i])
    for i in range(ec_cw):
        for blk in ec_blocks:
            codewords.append(blk[i])

    # Place function patterns
    size = version * 4 + 17
    grid = [[False] * size for _ in range(size)]
    is_func = [[False] * size for _ in range(size)]

    def set_func(x: int, y: int, val: bool) -> None:
        grid[y][x] = val
        is_func[y][x] = True

    # Finder patterns + separators
    for fx, fy in ((0, 0), (size - 7, 0), (0, size - 7)):
        for dy in range(-1, 8):
            for dx in range(-1, 8):
                xx, yy = fx + dx, fy + dy
                if 0 <= xx < size and 0 <= yy < size:
                    in_outer = 0 <= dx <= 6 and 0 <= dy <= 6 and (dx in (0, 6) or dy in (0, 6))
                    in_inner = 2 <= dx <= 4 and 2 <= dy <= 4
                    set_func(xx, yy, in_outer or in_inner)

    # Timing patterns
    for i in range(8, size - 8):
        set_func(i, 6, (i % 2) == 0)
        set_func(6, i, (i % 2) == 0)

    # Alignment patterns
    pos = _ALIGN_POSITIONS[version]
    for cy in pos:
        for cx in pos:
            if (cx == 6 and cy == 6) or (cx == 6 and cy == size - 7) or (cx == size - 7 and cy == 6):
                continue
            for dy in range(-2, 3):
                for dx in range(-2, 3):
                    val = max(abs(dx), abs(dy)) != 1
                    set_func(cx + dx, cy + dy, val)

    # Reserve format info areas + dark module
    for i in range(9):
        if i != 6:
            is_func[8][i] = True
            is_func[i][8] = True
    for i in range(8):
        is_func[8][size - 1 - i] = True
        is_func[size - 1 - i][8] = True
    set_func(8, size - 8, True)

    # Reserve version info areas (version >= 7)
    if version >= 7:
        vbits = _version_bits(version)
        for i in range(18):
            bit = bool((vbits >> i) & 1)
            a = size - 11 + (i % 3)
            b = i // 3
            set_func(a, b, bit)
            set_func(b, a, bit)

    # Place data bits in upward/downward zigzag
    bit_idx = 0
    total_data_bits = len(codewords) * 8
    upward = True
    x = size - 1
    while x > 0:
        if x == 6:
            x -= 1
        ys = range(size - 1, -1, -1) if upward else range(size)
        for y in ys:
            for dx in (0, -1):
                xx = x + dx
                if not is_func[y][xx]:
                    bit = False
                    if bit_idx < total_data_bits:
                        bit = bool((codewords[bit_idx >> 3] >> (7 - (bit_idx & 7))) & 1)
                        bit_idx += 1
                    grid[y][xx] = bit
        upward = not upward
        x -= 2

    # Choose best mask (0..7) by simple penalty score
    def mask_cond(m: int, r: int, c: int) -> bool:
        if m == 0:
            return (r + c) % 2 == 0
        if m == 1:
            return r % 2 == 0
        if m == 2:
            return c % 3 == 0
        if m == 3:
            return (r + c) % 3 == 0
        if m == 4:
            return ((r // 2) + (c // 3)) % 2 == 0
        if m == 5:
            return ((r * c) % 2) + ((r * c) % 3) == 0
        if m == 6:
            return (((r * c) % 2) + ((r * c) % 3)) % 2 == 0
        return (((r + c) % 2) + ((r * c) % 3)) % 2 == 0

    def draw_format(mat: list[list[bool]], m: int) -> None:
        # ECC level L = 0b01
        fb = _format_bits(0b01, m)
        for i in range(6):
            mat[8][i] = bool((fb >> (14 - i)) & 1)
        mat[8][7] = bool((fb >> 8) & 1)
        mat[8][8] = bool((fb >> 7) & 1)
        mat[7][8] = bool((fb >> 6) & 1)
        for i in range(6):
            mat[5 - i][8] = bool((fb >> (5 - i)) & 1)
        for i in range(8):
            mat[size - 1 - i][8] = bool((fb >> (14 - i)) & 1)
        for i in range(7):
            mat[8][size - 7 + i] = bool((fb >> (6 - i)) & 1)

    def penalty(mat: list[list[bool]]) -> int:
        score = 0
        # Rule 1: runs of 5+
        for r in range(size):
            run = 1
            for c in range(1, size):
                if mat[r][c] == mat[r][c - 1]:
                    run += 1
                    if run == 5:
                        score += 3
                    elif run > 5:
                        score += 1
                else:
                    run = 1
        for c in range(size):
            run = 1
            for r in range(1, size):
                if mat[r][c] == mat[r - 1][c]:
                    run += 1
                    if run == 5:
                        score += 3
                    elif run > 5:
                        score += 1
                else:
                    run = 1
        # Rule 2: 2x2 blocks
        for r in range(size - 1):
            for c in range(size - 1):
                v = mat[r][c]
                if v == mat[r][c + 1] == mat[r + 1][c] == mat[r + 1][c + 1]:
                    score += 3
        return score

    best_mat = grid
    best_pen = 10**9
    for m in range(8):
        cand = [row[:] for row in grid]
        for r in range(size):
            for c in range(size):
                if not is_func[r][c] and mask_cond(m, r, c):
                    cand[r][c] = not cand[r][c]
        draw_format(cand, m)
        p = penalty(cand)
        if p < best_pen:
            best_pen = p
            best_mat = cand
    return best_mat


def render_qr_svg(text: str, *, border: int = 3, dark: str = "#1B1B1B", light: str = "#FFFFFF") -> str:
    mat = encode_qr_matrix(text)
    n = len(mat)
    total = n + border * 2
    rects = []
    for y, row in enumerate(mat):
        x = 0
        while x < n:
            if row[x]:
                x0 = x
                while x < n and row[x]:
                    x += 1
                rects.append(f'<rect x="{x0 + border}" y="{y + border}" width="{x - x0}" height="1"/>')
            else:
                x += 1
    body = "".join(rects)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {total} {total}" '
        f'shape-rendering="crispEdges">'
        f'<rect width="{total}" height="{total}" fill="{light}"/>'
        f'<g fill="{dark}">{body}</g></svg>'
    )


def render_qr_data_uri(text: str) -> str:
    svg = render_qr_svg(text)
    b64 = base64.b64encode(svg.encode("utf-8")).decode("ascii")
    return f"data:image/svg+xml;base64,{b64}"
