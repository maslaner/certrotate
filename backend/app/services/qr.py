"""Minimal offline QR Code encoder: byte mode, error-correction level M, versions 1-10 (up to 213 bytes),
output as an SVG string. Written for otpauth:// URIs so no third-party library or network call is needed."""

# version -> (ec codewords per block, [(block count, data codewords per block), ...])
_BLOCKS_M = {1: (10, [(1, 16)]), 2: (16, [(1, 28)]), 3: (26, [(1, 44)]), 4: (18, [(2, 32)]), 5: (24, [(2, 43)]), 6: (16, [(4, 27)]),
             7: (18, [(4, 31)]), 8: (22, [(2, 38), (2, 39)]), 9: (22, [(3, 36), (2, 37)]), 10: (26, [(4, 43), (1, 44)])}
_ALIGN = {1: [], 2: [6, 18], 3: [6, 22], 4: [6, 26], 5: [6, 30], 6: [6, 34], 7: [6, 22, 38], 8: [6, 24, 42], 9: [6, 26, 46], 10: [6, 28, 50]}
_EC_M = 0b00

_EXP, _LOG = [0] * 512, [0] * 256
_x = 1
for _i in range(255):
    _EXP[_i] = _x
    _LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _EXP[_i] = _EXP[_i - 255]


def _gmul(a, b):
    return 0 if a == 0 or b == 0 else _EXP[_LOG[a] + _LOG[b]]


def _rs_generator(n):
    g = [1]
    for i in range(n):
        nxt = [0] * (len(g) + 1)
        for j, c in enumerate(g):
            nxt[j] ^= c
            nxt[j + 1] ^= _gmul(c, _EXP[i])
        g = nxt
    return g


def _rs_remainder(data, n):
    gen = _rs_generator(n)
    rem = list(data) + [0] * n
    for i in range(len(data)):
        coef = rem[i]
        if coef:
            for j in range(1, len(gen)):
                rem[i + j] ^= _gmul(gen[j], coef)
    return rem[len(data):]


def _capacity(version):
    ec, groups = _BLOCKS_M[version]
    return sum(n * d for n, d in groups)


def _bch(value, poly, bits=0):
    n = poly.bit_length() - 1
    v = value << n
    while v.bit_length() > n:
        v ^= poly << (v.bit_length() - poly.bit_length())
    return (value << n) | v


def _codewords(data, version):
    cap = _capacity(version)
    bits = "0100" + format(len(data), "08b" if version < 10 else "016b") + "".join(format(b, "08b") for b in data)
    bits += "0" * min(4, cap * 8 - len(bits))
    bits += "0" * (-len(bits) % 8)
    words = [int(bits[i:i + 8], 2) for i in range(0, len(bits), 8)]
    pad = (0xEC, 0x11)
    while len(words) < cap:
        words.append(pad[(len(words) - len(bits) // 8) % 2])
    ec_len, groups = _BLOCKS_M[version]
    blocks, pos = [], 0
    for n, d in groups:
        for _ in range(n):
            blocks.append(words[pos:pos + d])
            pos += d
    ecs = [_rs_remainder(b, ec_len) for b in blocks]
    out = []
    for i in range(max(len(b) for b in blocks)):
        out += [b[i] for b in blocks if i < len(b)]
    for i in range(ec_len):
        out += [e[i] for e in ecs]
    return out


class _Matrix:
    def __init__(self, version):
        self.v, self.n = version, 17 + 4 * version
        self.m = [[None] * self.n for _ in range(self.n)]
        self._finders()
        self._alignment()
        for i in range(8, self.n - 8):
            self.m[6][i] = self.m[i][6] = (i % 2 == 0)
        self.m[self.n - 8][8] = True
        self.reserved = [[c is not None for c in row] for row in self.m]
        for i in range(9):
            self.reserved[8][i] = self.reserved[i][8] = True
        for i in range(8):
            self.reserved[8][self.n - 1 - i] = self.reserved[self.n - 1 - i][8] = True
        if version >= 7:
            for i in range(6):
                for j in range(3):
                    self.reserved[i][self.n - 11 + j] = self.reserved[self.n - 11 + j][i] = True

    def _finders(self):
        for r, c in ((0, 0), (0, self.n - 7), (self.n - 7, 0)):
            for i in range(-1, 8):
                for j in range(-1, 8):
                    if 0 <= r + i < self.n and 0 <= c + j < self.n:
                        self.m[r + i][c + j] = (0 <= i <= 6 and j in (0, 6)) or (0 <= j <= 6 and i in (0, 6)) or (2 <= i <= 4 and 2 <= j <= 4)

    def _alignment(self):
        pos = _ALIGN[self.v]
        for r in pos:
            for c in pos:
                if self.m[r][c] is not None:
                    continue
                for i in range(-2, 3):
                    for j in range(-2, 3):
                        self.m[r + i][c + j] = max(abs(i), abs(j)) != 1

    def place(self, codewords):
        bits = [(w >> (7 - k)) & 1 for w in codewords for k in range(8)]
        idx, up = 0, True
        col = self.n - 1
        while col > 0:
            if col == 6:
                col -= 1
            rows = range(self.n - 1, -1, -1) if up else range(self.n)
            for r in rows:
                for c in (col, col - 1):
                    if not self.reserved[r][c] and self.m[r][c] is None:
                        self.m[r][c] = bool(bits[idx]) if idx < len(bits) else False
                        idx += 1
            up = not up
            col -= 2

    @staticmethod
    def _mask_fn(k):
        return [lambda r, c: (r + c) % 2 == 0, lambda r, c: r % 2 == 0, lambda r, c: c % 3 == 0, lambda r, c: (r + c) % 3 == 0,
                lambda r, c: (r // 2 + c // 3) % 2 == 0, lambda r, c: (r * c) % 2 + (r * c) % 3 == 0,
                lambda r, c: ((r * c) % 2 + (r * c) % 3) % 2 == 0, lambda r, c: ((r + c) % 2 + (r * c) % 3) % 2 == 0][k]

    def finished(self, mask):
        fn, n = self._mask_fn(mask), self.n
        g = [[bool(self.m[r][c]) ^ (not self.reserved[r][c] and fn(r, c)) for c in range(n)] for r in range(n)]
        fmt = _bch((_EC_M << 3) | mask, 0x537, 10) ^ 0x5412
        for i in range(15):
            bit = bool((fmt >> i) & 1)
            g[i if i < 6 else i + 1 if i < 8 else n - 15 + i][8] = bit
            g[8][n - 1 - i if i < 8 else 15 - i if i < 9 else 14 - i] = bit
        g[n - 8][8] = True
        if self.v >= 7:
            ver = _bch(self.v, 0x1F25, 12)
            for i in range(18):
                bit = bool((ver >> i) & 1)
                g[i // 3][i % 3 + n - 11] = bit
                g[i % 3 + n - 11][i // 3] = bit
        return g


def _penalty(g):
    n, score = len(g), 0
    for grid in (g, [list(r) for r in zip(*g, strict=True)]):
        for row in grid:
            run = 1
            for i in range(1, n):
                if row[i] == row[i - 1]:
                    run += 1
                else:
                    score += run - 2 if run >= 5 else 0
                    run = 1
            score += run - 2 if run >= 5 else 0
            s = "".join("1" if x else "0" for x in row)
            score += 40 * (s.count("10111010000") + s.count("00001011101"))
    for r in range(n - 1):
        for c in range(n - 1):
            if g[r][c] == g[r][c + 1] == g[r + 1][c] == g[r + 1][c + 1]:
                score += 3
    dark = sum(sum(r) for r in g)
    score += 10 * (abs(dark * 100 // (n * n) - 50) // 5)
    return score


def matrix(text, mask=None):
    data = text.encode("utf-8")
    version = next((v for v in range(1, 11) if len(data) <= _capacity(v) - (2 if v < 10 else 3)), None)
    if version is None:
        raise ValueError("text too long for the built-in QR encoder")
    m = _Matrix(version)
    m.place(_codewords(data, version))
    if mask is not None:
        return m.finished(mask)
    return min((m.finished(k) for k in range(8)), key=_penalty)


def svg(text, scale=6, border=4, fg="#000", bg="#fff"):
    g = matrix(text)
    n = len(g)
    size = (n + 2 * border) * scale
    path = "".join(f"M{c + border},{r + border}h1v1h-1z" for r in range(n) for c in range(n) if g[r][c])
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {n + 2 * border} {n + 2 * border}" width="{size}" height="{size}" shape-rendering="crispEdges">'
            f'<rect width="100%" height="100%" fill="{bg}"/><path d="{path}" fill="{fg}"/></svg>')
