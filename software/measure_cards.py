"""Measure the first-round biscuit cards on the original RGB PNGs."""
from fractions import Fraction
from pathlib import Path
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]


def measure(image_path):
    with Image.open(image_path) as image:
        if image.size != (1536, 1024) or image.mode != "RGB":
            raise ValueError("The measurement uses a 1536 by 1024 RGB image.")
        pixels = image.load()
        background = {
            y: Fraction(sum(pixels[x, y][2] for x in range(103, 109)), 6)
            for y in range(670, 788)
        }

        def difference(x, y):
            return background[y] - pixels[x, y][2]

        def crossing(x, y, dx, dy):
            near = difference(x, y)
            far = difference(x + dx, y + dy)
            if not far < 15 <= near:
                raise ValueError("No blue-channel crossing at the selected boundary.")
            return (15 - near) / (far - near)

        rows = {}
        for y in background:
            hits = [
                x for x in range(100, 420)
                if difference(x, y) >= 15
                and all(value > limit for value, limit in zip(pixels[x, y], (180, 178, 150)))
            ]
            if len(hits) > 180:
                rows[y] = hits
        if not rows:
            raise ValueError("No qualifying rows.")
        left = min(xs[0] - crossing(xs[0], y, -1, 0) for y, xs in rows.items())
        right = max(xs[-1] + crossing(xs[-1], y, 1, 0) for y, xs in rows.items())
        top = min(y - crossing(x, y, 0, -1) for y, xs in rows.items()
                  for x in xs if difference(x, y-1) < 15)
        bottom = max(y + crossing(x, y, 0, 1) for y, xs in rows.items()
                     for x in xs if difference(x, y+1) < 15)
        return left, right, top, bottom


def assess(boundaries):
    left, right, top, bottom = boundaries
    x, y = (left + right) / 2, (top + bottom) / 2
    return {
        "width": right - left, "height": bottom - top,
        "center_x": x, "center_y": y,
        "center_pass": 220 <= x <= 260 and 731 <= y <= 742,
        "size_pass": (right - left, bottom - top) == (260, 82),
    }


if __name__ == "__main__":
    for name in ("P45", "P49", "P71"):
        bounds = measure(ROOT / "artwork/prospective/round-1" / (name + ".png"))
        print(name, *(str(value) for value in bounds), assess(bounds))
