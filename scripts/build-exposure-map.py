"""Cuts the exposure page's offline map out of Natural Earth (public domain).

    python scripts/build-exposure-map.py <folder with the two .geojson files> <output .json>

Input: Natural Earth 5.1.2, 1:50m, "admin 0 countries (lakes)" and "admin 1 states and provinces
(lakes)", from https://github.com/nvkelso/natural-earth-vector (tag v5.1.2, folder geojson).
Run by hand when the map should change; the result is committed. Nothing downloads at run time.
"""

import json
import sys
from pathlib import Path

# west, south, east, north: the areas in exposure/policy.py, with room around them
WINDOWS = [(-180, 14, -58, 75), (170, 48, 180, 58), (140, 10, 150, 23), (-175, -18, -165, -10)]
TOLERANCE = 0.012  # degrees, about a kilometre
SCALE = 100


def simplify(points: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """Douglas-Peucker without recursion. A ring is cut at its farthest point first."""

    if len(points) < 5:
        return points
    x0, y0 = points[0]
    middle = max(
        range(len(points)), key=lambda i: (points[i][0] - x0) ** 2 + (points[i][1] - y0) ** 2
    )
    keep = {0, middle, len(points) - 1}
    work = [(0, middle), (middle, len(points) - 1)]
    while work:
        a, b = work.pop()
        (ax, ay), (bx, by) = points[a], points[b]
        dx, dy = bx - ax, by - ay
        length = (dx * dx + dy * dy) ** 0.5 or 1.0
        best, where = 0.0, a
        for i in range(a + 1, b):
            off = abs(dy * (points[i][0] - ax) - dx * (points[i][1] - ay)) / length
            if off > best:
                best, where = off, i
        if best > TOLERANCE:
            keep.add(where)
            work += [(a, where), (where, b)]
    return [points[i] for i in sorted(keep)]


def rings(geometry: dict) -> list[list[int]]:
    polygons = geometry["coordinates"]
    if geometry["type"] == "Polygon":
        polygons = [polygons]
    out = []
    for polygon in polygons:
        for ring in polygon:
            lons, lats = [p[0] for p in ring], [p[1] for p in ring]
            box = (min(lons), min(lats), max(lons), max(lats))
            if not any(
                box[0] <= e and box[2] >= w and box[1] <= n and box[3] >= s
                for w, s, e, n in WINDOWS
            ):
                continue
            flat: list[int] = []
            for lon, lat in simplify([(p[0], p[1]) for p in ring]):
                flat += [round(lon * SCALE), round(lat * SCALE)]
            if len(flat) >= 8:
                # each point after the first is stored as the step from the one before it
                out.append(flat[:2] + [b - a for a, b in zip(flat, flat[2:], strict=False)])
    return out


def main(source: Path, target: Path) -> None:
    def features(name: str) -> list[dict]:
        return json.loads((source / name).read_text(encoding="utf-8"))["features"]

    states = [
        {"code": f["properties"]["postal"], "rings": rings(f["geometry"])}
        for f in features("ne_50m_admin_1_states_provinces_lakes.geojson")
        if f["properties"]["adm0_a3"] == "USA"
    ]
    land = [
        ring
        for f in features("ne_50m_admin_0_countries_lakes.geojson")
        if f["properties"]["ADM0_A3"] != "USA"
        for ring in rings(f["geometry"])
    ]
    states = sorted((s for s in states if s["rings"]), key=lambda s: s["code"])
    text = json.dumps({"scale": SCALE, "states": states, "land": land}, separators=(",", ":"))
    target.write_text(text + "\n", encoding="utf-8", newline="\n")
    print(f"{target}: {len(states)} states, {len(land)} other outlines, {len(text) // 1024} KB")


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
