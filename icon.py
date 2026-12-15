"""python3 icon.py  erzeugt apple-touch-icon.png (180x180) ohne Fremdpakete."""
import struct
import zlib

N = 180


def mischen(a, b, t):
    return tuple(round(x + (y - x) * t) for x, y in zip(a, b))


def dreieck(px, py, a, b, c):
    def v(p, q, r):
        return (p[0] - r[0]) * (q[1] - r[1]) - (q[0] - r[0]) * (p[1] - r[1])
    p = (px, py)
    d = (v(p, a, b), v(p, b, c), v(p, c, a))
    return not (any(x < 0 for x in d) and any(x > 0 for x in d))


BERGE = [((-20, 180), (60, 70), (140, 180), (60, 70, 100)),   # hinten, blaugrau
         ((40, 180), (112, 52), (200, 180), (36, 74, 116))]    # vorn, dunkler
KAPPEN = [((112, 52), (97, 80), (127, 80)), ((60, 70), (49, 90), (72, 90))]
rows = []
for y in range(N):
    row = bytearray([0])
    for x in range(N):
        c = mischen((10, 76, 150), (140, 205, 243), y / N)
        if (x - 138) ** 2 + (y - 44) ** 2 < 17 ** 2:
            c = (255, 205, 70)
        for a, b, d, farbe in BERGE:
            if dreieck(x, y, a, b, d):
                c = farbe
        for a, b, d in KAPPEN:
            if dreieck(x, y, a, b, d) and y < 92:
                c = (245, 250, 255)
        row += bytes(c)
    rows.append(bytes(row))


def chunk(typ, data):
    return struct.pack('>I', len(data)) + typ + data + struct.pack('>I', zlib.crc32(typ + data))


png = b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', N, N, 8, 2, 0, 0, 0)) \
    + chunk(b'IDAT', zlib.compress(b''.join(rows), 9)) + chunk(b'IEND', b'')
open('apple-touch-icon.png', 'wb').write(png)
