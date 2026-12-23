"""Draw the A.G.I.C.I. icon and write agici.ico, agici.png and agici.svg next to this file.

The mark is the one in design/mockup-v2.html: a rounded square with the 135-degree gradient from
--accent to --ai. A white "A" whose crossbar is a rising price line is added so the icon can be told
apart in a taskbar. Standard library only, so the result is the same on every computer:

    python packaging/icon/make_icon.py
"""

import math
import struct
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
ACCENT = (0x4F, 0x8C, 0xFF)
AI = (0xA9, 0x8B, 0xFF)
SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)
RADIUS = 7 / 24  # border-radius 7px on a 24px square, as in the design

# Lines on a unit square: (points, width). Small sizes get heavier strokes and a plain crossbar.
LEGS = ((0.25, 0.77), (0.50, 0.23), (0.75, 0.77))
TREND = ((0.355, 0.625), (0.465, 0.555), (0.535, 0.605), (0.645, 0.50))
BAR = ((0.36, 0.60), (0.64, 0.60))


def strokes(size: int) -> list[tuple[tuple[tuple[float, float], ...], float]]:
    if size <= 24:
        return [(LEGS, 0.125), (BAR, 0.11)]
    return [(LEGS, 0.095), (TREND, 0.062)]


def segment_distance(x: float, y: float, a: tuple[float, float], b: tuple[float, float]) -> float:
    dx, dy = b[0] - a[0], b[1] - a[1]
    t = max(0.0, min(1.0, ((x - a[0]) * dx + (y - a[1]) * dy) / (dx * dx + dy * dy)))
    return math.hypot(x - a[0] - t * dx, y - a[1] - t * dy)


def coverage(distance: float, size: int) -> float:
    """Signed distance (negative inside, unit square) to 0..1 pixel coverage."""
    return max(0.0, min(1.0, 0.5 - distance * size))


def render(size: int) -> bytes:
    """Rows of RGBA, top to bottom."""
    lines = strokes(size)
    out = bytearray()
    for row in range(size):
        for column in range(size):
            x, y = (column + 0.5) / size, (row + 0.5) / size
            qx, qy = abs(x - 0.5) - 0.5 + RADIUS, abs(y - 0.5) - 0.5 + RADIUS
            square = math.hypot(max(qx, 0), max(qy, 0)) + min(max(qx, qy), 0) - RADIUS
            ink = max(
                coverage(segment_distance(x, y, a, b) - width / 2, size)
                for points, width in lines
                for a, b in zip(points, points[1:], strict=False)
            )
            mix = (x + y) / 2
            for low, high in zip(ACCENT, AI, strict=True):
                base = low + (high - low) * mix
                out.append(round(base + (255 - base) * ink))
            out.append(round(255 * coverage(square, size)))
    return bytes(out)


def png(size: int, rgba: bytes) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    stride = size * 4
    raw = b"".join(b"\0" + rgba[i : i + stride] for i in range(0, len(rgba), stride))
    header = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(raw, 9))
        + chunk(b"IEND", b"")
    )


def dib(size: int, rgba: bytes) -> bytes:
    """32-bit bitmap for an .ico: bottom-up BGRA followed by an all-zero mask (alpha is used)."""
    stride = size * 4
    rows = [rgba[i : i + stride] for i in range(0, len(rgba), stride)]
    pixels = bytearray()
    for row in reversed(rows):
        for i in range(0, stride, 4):
            pixels += bytes((row[i + 2], row[i + 1], row[i], row[i + 3]))
    mask = bytes(((size + 31) // 32) * 4 * size)
    header = struct.pack("<IiiHHIIiiII", 40, size, size * 2, 1, 32, 0, len(pixels), 0, 0, 0, 0)
    return header + bytes(pixels) + mask


def ico(images: dict[int, bytes]) -> bytes:
    # Old parts of Windows and the installer read only bitmaps; PNG is used for 256 as usual.
    blobs = [(size, png(size, rgba) if size == 256 else dib(size, rgba)) for size, rgba in images.items()]
    offset = 6 + 16 * len(blobs)
    entries = b""
    for size, blob in blobs:
        entries += struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(blob), offset)
        offset += len(blob)
    return struct.pack("<HHH", 0, 1, len(blobs)) + entries + b"".join(blob for _, blob in blobs)


def svg() -> str:
    def path(points: tuple[tuple[float, float], ...]) -> str:
        return "M" + "L".join(f"{x * 48:g} {y * 48:g}" for x, y in points)

    lines = "".join(
        f'<path d="{path(points)}" stroke-width="{width * 48:g}"/>' for points, width in strokes(48)
    )
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 48 48"><defs>'
        '<linearGradient id="g" x1="0" y1="0" x2="1" y2="1"><stop stop-color="#4f8cff"/>'
        '<stop offset="1" stop-color="#a98bff"/></linearGradient></defs>'
        f'<rect width="48" height="48" rx="{RADIUS * 48:g}" fill="url(#g)"/>'
        f'<g fill="none" stroke="#fff" stroke-linecap="round" stroke-linejoin="round">{lines}</g>'
        "</svg>\n"
    )


def main() -> None:
    images = {size: render(size) for size in SIZES}
    (HERE / "agici.ico").write_bytes(ico(images))
    (HERE / "agici.png").write_bytes(png(256, images[256]))
    (HERE / "agici.svg").write_text(svg(), encoding="utf-8", newline="\n")
    print("wrote agici.ico with sizes", ", ".join(map(str, SIZES)))


if __name__ == "__main__":
    main()
