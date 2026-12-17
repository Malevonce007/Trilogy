"""Build the app icons from a white-on-black emblem image.

    py -m pip install Pillow
    py tools/make_icons.py tools/logo-source.png

tools/logo-source.png is the wings logo, inverted to white on black.

Writes assets/trilogymd.ico, assets/icon.png and assets/emblem.png.
"""

import sys
from pathlib import Path

from PIL import Image, ImageDraw

ASSETS = Path(__file__).resolve().parent.parent / "assets"


def emblem_mask(src: Path) -> Image.Image:
    gray = Image.open(src).convert("L")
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
    out.paste(m, ((size - m.width) // 2, (size - m.height) // 2))
    return out


def icon_frame(mask: Image.Image, size: int) -> Image.Image:
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    radius = max(2, size // 5)
    bg = Image.new("L", (size, size), 0)
    ImageDraw.Draw(bg).rounded_rectangle((0, 0, size - 1, size - 1), radius, fill=255)
    img.paste((0, 0, 0, 255), mask=bg)
    fill = 0.92 if size <= 24 else 0.84   # the wings are wide and flat, so they can fill more
    img.paste((255, 255, 255, 255), mask=square(mask, size, fill))
    return img


def main() -> None:
    src = Path(sys.argv[1])
    mask = emblem_mask(src)
    ASSETS.mkdir(exist_ok=True)

    sizes = [16, 20, 24, 32, 40, 48, 64, 128, 256]
    frames = [icon_frame(mask, s) for s in sizes]
    # BMP entries, not PNG: older readers (Tk's own .ico loader among them) only understand BMP
    frames[-1].save(ASSETS / "trilogymd.ico", sizes=[(s, s) for s in sizes], append_images=frames[:-1],
                    bitmap_format="bmp")
    frames[-1].save(ASSETS / "icon.png")

    white = Image.new("RGBA", (128, 128), (255, 255, 255, 0))
    white.putalpha(square(mask, 128, 1.0))
    white = white.crop(white.getbbox())   # tight, so it sits right above the title
    white.save(ASSETS / "emblem.png")
    print("wrote", *(p.name for p in ASSETS.iterdir()))


if __name__ == "__main__":
    main()
