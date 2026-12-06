"""Draw the phone app's art: the night-sky wallpaper, the emblem shown above the chat, and the Android and iOS
launcher icons. Everything is drawn here from shapes, so no picture files are needed as a source.

Run from the repo root:
    uv run --no-project --with pillow python scripts/make-app-art.py
"""
from __future__ import annotations

import random
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

APP = Path(__file__).resolve().parent.parent / "apps" / "phone"
NIGHT_TOP, NIGHT_BOTTOM = (8, 12, 28), (24, 32, 64)
GOLD = (222, 184, 104)


def sky(size: int) -> Image.Image:
    """A dark blue gradient with a scatter of small stars."""
    im = Image.new("RGB", (size, size))
    d = ImageDraw.Draw(im)
    for y in range(size):
        t = y / (size - 1)
        d.line([(0, y), (size, y)], fill=tuple(round(a + (b - a) * t) for a, b in zip(NIGHT_TOP, NIGHT_BOTTOM)))
    rnd = random.Random(7)  # the same stars every run
    for _ in range(size // 3):
        x, y, r = rnd.uniform(0, size), rnd.uniform(0, size), rnd.choice((0.6, 0.8, 1.0, 1.4))
        level = rnd.randint(140, 255)
        d.ellipse([x - r, y - r, x + r, y + r], fill=(level, level, min(255, level + 20)))
    return im


def emblem(size: int, background: tuple[int, int, int] | None = None, scale: int = 4) -> Image.Image:
    """A gold ring with sound-wave bars inside: the assistant listening. Transparent around it unless a
    background colour is given."""
    big = size * scale
    im = Image.new("RGBA", (big, big), (*background, 255) if background else (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    pad, ring = big * 0.08, big * 0.045
    d.ellipse([pad, pad, big - pad, big - pad], outline=(*GOLD, 255), width=round(ring))
    bars = [0.22, 0.42, 0.62, 0.42, 0.22]
    width = big * 0.07
    gap = big * 0.045
    left = (big - (len(bars) * width + (len(bars) - 1) * gap)) / 2
    for i, h in enumerate(bars):
        x = left + i * (width + gap)
        half = big * h / 2
        d.rounded_rectangle([x, big / 2 - half, x + width, big / 2 + half], radius=width / 2, fill=(*GOLD, 255))
    return im.resize((size, size), Image.LANCZOS)


def icon(size: int) -> Image.Image:
    """A launcher icon: the emblem on the night sky, square and opaque (the system rounds or masks it)."""
    base = sky(size).convert("RGBA")
    base.alpha_composite(emblem(round(size * 0.8)), (round(size * 0.1), round(size * 0.1)))
    return base.convert("RGB")


def save(im: Image.Image, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    im.save(path, optimize=True)


def main() -> None:
    save(sky(768).filter(ImageFilter.GaussianBlur(0.3)), APP / "assets/art/sky.png")
    save(emblem(640), APP / "assets/art/medallion.png")

    res = APP / "android/app/src/main/res"
    for density, launcher in {"mdpi": 48, "hdpi": 72, "xhdpi": 96, "xxhdpi": 144, "xxxhdpi": 192}.items():
        adaptive = launcher * 9 // 4  # adaptive icon layers are 108 dp against the 48 dp icon
        save(icon(launcher), res / f"mipmap-{density}/ic_launcher.png")
        save(Image.new("RGB", (adaptive, adaptive), NIGHT_BOTTOM), res / f"mipmap-{density}/ic_launcher_background.png")
        # The foreground's middle two thirds is what shows inside the system's mask.
        fg = Image.new("RGBA", (adaptive, adaptive), (*NIGHT_BOTTOM, 255))
        inner = round(adaptive * 0.5)
        fg.alpha_composite(emblem(inner), ((adaptive - inner) // 2, (adaptive - inner) // 2))
        save(fg.convert("RGB"), res / f"mipmap-{density}/ic_launcher_foreground.png")

    ios = APP / "ios/Runner/Assets.xcassets/AppIcon.appiconset"
    for points, scales in {20: (1, 2, 3), 29: (1, 2, 3), 40: (1, 2, 3), 60: (2, 3), 76: (1, 2), 83.5: (2,),
                           1024: (1,)}.items():
        for s in scales:
            name = f"{points:g}x{points:g}@{s}x"
            save(icon(round(points * s)), ios / f"Icon-App-{name}.png")
    print("app art written")


if __name__ == "__main__":
    main()
