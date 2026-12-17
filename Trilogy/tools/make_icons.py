"""Build the app icons from an emblem image.

The emblem can be light on dark or dark on light (a black logo on white is
turned into a white logo); the icon always gets a black background.

    py -m pip install Pillow
    py tools/make_icons.py path/to/emblem.jpg

Writes assets/trilogy.ico, assets/icon.png and assets/emblem.png.
"""

import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageOps, ImageStat

ASSETS = Path(__file__).resolve().parent.parent / "assets"


def emblem_mask(src: Path) -> Image.Image:
    gray = Image.open(src).convert("L")
    if ImageStat.Stat(gray).mean[0] > 128:   # mostly light: dark logo on white
        gray = ImageOps.invert(gray)
    # drop JPEG noise in the background and make the logo itself fully opaque
    gray = gray.point(lambda v: 0 if v < 40 else min(255, round((v - 40) * 255 / 175)))
    mask = gray.point(lambda v: 255 if v > 128 else 0)
    box = mask.getbbox()
    if not box:
        raise SystemExit("no light shape found in the image")
    return gray.crop(box)  # keep the anti-aliased edges


def square(mask: Image.Image, size: int, fill: float) -> Image.Image:
    """Emblem centred on a transparent square, taking `fill` of the width."""
    w, h = mask.size
    scale = size * fill / max(w, h)
    m = mask.resize((max(1, round(w * scale)), max(1, round(h * scale))), Image.LANCZOS)
    out = Image.new("L", (size, size), 0)
    # tall shapes look low when centred on their bbox; nudge those down a little less
    nudge = round(size * 0.02) if h >= w else 0
    out.paste(m, ((size - m.width) // 2, (size - m.height) // 2 + nudge))
    return out


def icon_frame(mask: Image.Image, size: int) -> Image.Image:
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    radius = max(2, size // 5)
    bg = Image.new("L", (size, size), 0)
    ImageDraw.Draw(bg).rounded_rectangle((0, 0, size - 1, size - 1), radius, fill=255)
    img.paste((14, 14, 16, 255), mask=bg)
    fill = 0.92 if size <= 24 else 0.84
    img.paste((255, 255, 255, 255), mask=square(mask, size, fill))
    return img


def main() -> None:
    src = Path(sys.argv[1])
    mask = emblem_mask(src)
    ASSETS.mkdir(exist_ok=True)

    sizes = [16, 20, 24, 32, 40, 48, 64, 128, 256]
    frames = [icon_frame(mask, s) for s in sizes]
    # BMP entries, not PNG: older readers (Tk's own .ico loader among them) only understand BMP
    frames[-1].save(ASSETS / "trilogy.ico", sizes=[(s, s) for s in sizes], append_images=frames[:-1],
                    bitmap_format="bmp")
    frames[-1].save(ASSETS / "icon.png")

    # window emblem: trimmed to the logo, at most 176 x 96 (shown at half size on normal DPI)
    scale = min(176 / mask.width, 96 / mask.height)
    m = mask.resize((round(mask.width * scale), round(mask.height * scale)), Image.LANCZOS)
    white = Image.new("RGBA", m.size, (255, 255, 255, 0))
    white.putalpha(m)
    white.save(ASSETS / "emblem.png")
    print("wrote", *(p.name for p in ASSETS.iterdir()))


if __name__ == "__main__":
    main()
