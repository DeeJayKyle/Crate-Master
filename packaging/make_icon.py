"""Generate packaging/cratemate.ico — the app icon used for the Windows .exe.

Amber waveform bars on the logo's dark background; drawn as shapes (not
text) so it stays legible at 16x16. Run: python packaging/make_icon.py
"""
import math
from pathlib import Path

from PIL import Image, ImageDraw

BG = (18, 17, 16, 255)        # logo background
AMBER = (240, 160, 48, 255)   # the app's accent
OUT = Path(__file__).resolve().parent / "cratemate.ico"


def draw(size: int = 256) -> Image.Image:
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([0, 0, size - 1, size - 1], radius=size // 5, fill=BG)
    bars = 7
    margin = size * 0.17
    width = (size - 2 * margin) / bars
    mid = size / 2
    for i in range(bars):
        x = i / (bars - 1)
        # same family of curves as the in-app waveform, peaked in the middle
        v = 0.35 + 0.65 * math.sin(math.pi * x) * (0.75 + 0.25 * math.cos(x * 9))
        h = (size * 0.62) * v
        x0 = margin + i * width + width * 0.16
        x1 = margin + (i + 1) * width - width * 0.16
        d.rounded_rectangle([x0, mid - h / 2, x1, mid + h / 2],
                            radius=(x1 - x0) / 2, fill=AMBER)
    return img


if __name__ == "__main__":
    draw().save(OUT, sizes=[(16, 16), (24, 24), (32, 32), (48, 48),
                            (64, 64), (128, 128), (256, 256)])
    print(f"wrote {OUT}")
