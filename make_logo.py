"""Draws the logo (a power symbol in a basalt-column hexagon) as assets/logo.png and assets/icon.ico."""
import math
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw

N = 1024
OUT = Path(__file__).parent / "assets"


def hexagon(r, cx=N / 2, cy=N / 2):
    return [(cx + r * math.cos(math.radians(a)), cy + r * math.sin(math.radians(a))) for a in range(-90, 270, 60)]


def rounded(points, radius):
    """A mask of the polygon with rounded corners."""
    m = Image.new("L", (N, N), 0)
    d = ImageDraw.Draw(m)
    c = N / 2
    far = max(math.hypot(x - c, y - c) for x, y in points)
    k = 1 - radius / (far * math.cos(math.radians(30)))
    inner = [(c + (x - c) * k, c + (y - c) * k) for x, y in points]
    d.polygon(inner, fill=255)
    for i, p in enumerate(inner):
        q = inner[(i + 1) % len(inner)]
        n = math.hypot(q[0] - p[0], q[1] - p[1])
        ox, oy = (q[1] - p[1]) / n * radius, (p[0] - q[0]) / n * radius
        d.polygon([(p[0] + ox, p[1] + oy), (q[0] + ox, q[1] + oy), (q[0] - ox, q[1] - oy), (p[0] - ox, p[1] - oy)], fill=255)
        d.ellipse([p[0] - radius, p[1] - radius, p[0] + radius, p[1] + radius], fill=255)
    return m


def gradient(top, bottom):
    ramp = Image.linear_gradient("L").resize((N, N))
    return Image.composite(Image.new("RGB", (N, N), bottom), Image.new("RGB", (N, N), top), ramp)


def logo():
    shape = rounded(hexagon(500), 90)
    img = gradient("#6aa8ff", "#2f5bea")
    # The three visible faces of a column, as light and shade.
    shade = Image.new("L", (N, N), 0)
    d = ImageDraw.Draw(shade)
    h, c = hexagon(620), (N / 2, N / 2)
    d.polygon([c, h[1], h[2], h[3]], fill=46)
    d.polygon([c, h[3], h[4], h[5]], fill=18)
    img = Image.composite(Image.new("RGB", (N, N), "#0b1a5c"), img, shade)
    mark = Image.new("L", (N, N), 0)
    d = ImageDraw.Draw(mark)
    r, w, cy = 205, 78, N / 2 + 22
    box = [N / 2 - r, cy - r, N / 2 + r, cy + r]
    d.arc(box, -52, 232, fill=255, width=w)
    for a in (-52, 232):
        x, y = N / 2 + (r - w / 2) * math.cos(math.radians(a)), cy + (r - w / 2) * math.sin(math.radians(a))
        d.ellipse([x - w / 2, y - w / 2, x + w / 2, y + w / 2], fill=255)
    gap = Image.new("L", (N, N), 0)
    d.rounded_rectangle([N / 2 - w / 2, cy - 285, N / 2 + w / 2, cy - 30], w / 2, fill=255)
    img.paste("#ffffff", (0, 0), ImageChops.subtract(mark, gap))
    img.putalpha(shape)
    return img


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    big = logo()
    big.resize((512, 512), Image.LANCZOS).save(OUT / "logo.png", optimize=True)
    sizes = (16, 20, 24, 32, 48, 64, 128, 256)
    frames = [big.resize((s, s), Image.LANCZOS) for s in sizes]
    frames[-1].save(OUT / "icon.ico", sizes=[(s, s) for s in sizes], append_images=frames[:-1])
