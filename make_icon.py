"""Generate a 1024px supersampled high-craft Windows .ico & 256px PNG icon for Codex Switch Studio."""

from __future__ import annotations

from pathlib import Path
from PIL import Image, ImageDraw, ImageFilter


def _lerp_color(c1: tuple[int, int, int], c2: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    return (
        int(c1[0] + (c2[0] - c1[0]) * t),
        int(c1[1] + (c2[1] - c1[1]) * t),
        int(c1[2] + (c2[2] - c1[2]) * t),
    )


def _rounded_rect_mask(size: int, box: list[int], radius: int) -> Image.Image:
    mask = Image.new("L", (size, size), 0)
    d = ImageDraw.Draw(mask)
    d.rounded_rectangle(box, radius=radius, fill=255)
    return mask


def _vertical_gradient(size: int, top: tuple[int, int, int], bottom: tuple[int, int, int]) -> Image.Image:
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    px = img.load()
    for y in range(size):
        t = y / max(size - 1, 1)
        r, g, b = _lerp_color(top, bottom, t)
        for x in range(size):
            px[x, y] = (r, g, b, 255)
    return img


def _horizontal_gradient(size: int, left: tuple[int, int, int], right: tuple[int, int, int]) -> Image.Image:
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    px = img.load()
    for x in range(size):
        t = x / max(size - 1, 1)
        r, g, b = _lerp_color(left, right, t)
        for y in range(size):
            px[x, y] = (r, g, b, 255)
    return img


def _draw_capsule(
    canvas: Image.Image,
    box: list[int],
    c_left: tuple[int, int, int],
    c_right: tuple[int, int, int],
    knob_side: str,
) -> None:
    size = canvas.width
    x0, y0, x1, y1 = box
    h = y1 - y0
    r = h // 2

    # Soft colored ambient glow under capsule
    glow = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.rounded_rectangle([x0, y0 + 14, x1, y1 + 14], radius=r, fill=(*c_right, 78))
    glow = glow.filter(ImageFilter.GaussianBlur(24))
    canvas.alpha_composite(glow)

    # Gradient capsule track
    grad = _horizontal_gradient(size, c_left, c_right)
    mask = _rounded_rect_mask(size, box, r)
    track = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    track.paste(grad, (0, 0), mask)
    canvas.alpha_composite(track)

    # Subtle inner top specular edge on capsule
    spec = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    sd = ImageDraw.Draw(spec)
    sd.rounded_rectangle([x0 + 3, y0 + 3, x1 - 3, y1 - 3], radius=r - 3, outline=(255, 255, 255, 68), width=4)
    canvas.alpha_composite(spec)

    # Sculpted pearl-white knob + soft shadow
    inset = 22
    knob_d = h - inset * 2
    if knob_side == "right":
        kx0 = x1 - inset - knob_d
    else:
        kx0 = x0 + inset
    ky0 = y0 + inset
    kx1 = kx0 + knob_d
    ky1 = ky0 + knob_d

    kshadow = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    ksd = ImageDraw.Draw(kshadow)
    ksd.ellipse([kx0, ky0 + 10, kx1, ky1 + 10], fill=(15, 23, 42, 115))
    kshadow = kshadow.filter(ImageFilter.GaussianBlur(14))
    canvas.alpha_composite(kshadow)

    # Knob subtle top-to-bottom pearl gradient
    kgrad = _vertical_gradient(size, (255, 255, 255), (229, 236, 246))
    kmask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(kmask).ellipse([kx0, ky0, kx1, ky1], fill=255)
    knob_layer = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    knob_layer.paste(kgrad, (0, 0), kmask)
    canvas.alpha_composite(knob_layer)


def build_icon(assets_dir: Path) -> None:
    size = 1024
    canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))

    pad = 58
    tile_box = [pad, pad, size - pad, size - pad]
    tile_radius = 224

    # Ground shadow beneath squircle tile
    shadow = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    ImageDraw.Draw(shadow).rounded_rectangle(
        [pad + 6, pad + 26, size - pad - 6, size - pad + 26],
        radius=tile_radius,
        fill=(2, 6, 23, 105),
    )
    shadow = shadow.filter(ImageFilter.GaussianBlur(28))
    canvas.alpha_composite(shadow)

    # Rich obsidian-slate metallic tile
    bg_grad = _vertical_gradient(size, (30, 41, 59), (11, 17, 32))
    tile_mask = _rounded_rect_mask(size, tile_box, tile_radius)
    tile_layer = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    tile_layer.paste(bg_grad, (0, 0), tile_mask)
    canvas.alpha_composite(tile_layer)

    # Subtle ambient radial wash (upper-left indigo, lower-right emerald)
    wash = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    wd = ImageDraw.Draw(wash)
    wd.ellipse([120, 90, 740, 620], fill=(99, 102, 241, 34))
    wd.ellipse([280, 420, 920, 940], fill=(16, 185, 129, 30))
    wash = wash.filter(ImageFilter.GaussianBlur(110))
    wash_clipped = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    wash_clipped.paste(wash, (0, 0), tile_mask)
    canvas.alpha_composite(wash_clipped)

    # Crisp glass inner rim bevel
    rim = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    ImageDraw.Draw(rim).rounded_rectangle(
        [pad + 5, pad + 5, size - pad - 5, size - pad - 5],
        radius=tile_radius - 5,
        outline=(255, 255, 255, 42),
        width=6,
    )
    canvas.alpha_composite(rim)

    # Twin tactile switches (Upper: Relay Indigo -> Right; Lower: Official Emerald -> Left)
    _draw_capsule(canvas, [212, 272, 812, 464], (79, 70, 229), (129, 140, 248), knob_side="right")
    _draw_capsule(canvas, [212, 560, 812, 752], (5, 150, 105), (52, 211, 153), knob_side="left")

    assets_dir.mkdir(parents=True, exist_ok=True)
    png_256 = canvas.resize((256, 256), Image.Resampling.LANCZOS)
    png_256.save(assets_dir / "icon-256.png", format="PNG")

    ico_sizes = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
    canvas.save(assets_dir / "app.ico", format="ICO", sizes=ico_sizes)


if __name__ == "__main__":
    root = Path(__file__).resolve().parent
    build_icon(root / "assets")
    print("High-craft 1024px supersampled icon generated.")
