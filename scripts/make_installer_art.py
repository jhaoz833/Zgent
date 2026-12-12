"""生成 Inno Setup 安装向导的深色美术资源。

产物直接提交进仓库，CI 不需要 Pillow：

    installer/assets/wizard-large.bmp   164x314  左侧大图（欢迎 / 完成页）
    installer/assets/wizard-small.bmp   55x58    右上角小图（内页）

风格与桌面端一致：深空底 #090a0d / #111318、网格、蓝紫光晕、Zgent 图标与标语。

用法：

```bash
python scripts/make_installer_art.py
```
"""

from __future__ import annotations

import random
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "installer" / "assets"
ICON = ROOT / "zgent" / "web" / "icon.ico"

LARGE_SIZE = (164, 314)
SMALL_SIZE = (55, 58)

BG_TOP = (19, 22, 44)
BG_MID = (13, 15, 28)
BG_BOTTOM = (8, 9, 13)
ACCENT = (147, 169, 255)
VIOLET = (106, 75, 216)
BLUE = (47, 111, 224)

FONT_DIR = Path("C:/Windows/Fonts")
FONT_BOLD = FONT_DIR / "segoeuib.ttf"
FONT_REGULAR = FONT_DIR / "segoeui.ttf"
# 中文标语用雅黑；缺字体时退回英文标语，不让脚本直接失败。
FONT_CJK = FONT_DIR / "msyh.ttc"
FONT_CJK_BOLD = FONT_DIR / "msyhbd.ttc"


def load_font(candidates: list[Path], size: int) -> ImageFont.FreeTypeFont | None:
    for path in candidates:
        if path.is_file():
            try:
                return ImageFont.truetype(str(path), size)
            except OSError:
                continue
    return None


def vertical_gradient(size: tuple[int, int], stops: list[tuple[float, tuple[int, int, int]]]) -> Image.Image:
    """按 stops（位置 0~1 + 颜色）做竖向渐变。"""
    width, height = size
    column = Image.new("RGB", (1, height))
    pixels = column.load()
    assert pixels is not None
    for y in range(height):
        t = y / max(height - 1, 1)
        for index in range(len(stops) - 1):
            start_t, start_color = stops[index]
            end_t, end_color = stops[index + 1]
            if start_t <= t <= end_t:
                span = max(end_t - start_t, 1e-6)
                ratio = (t - start_t) / span
                pixels[0, y] = tuple(
                    round(start_color[channel] + (end_color[channel] - start_color[channel]) * ratio)
                    for channel in range(3)
                )
                break
        else:
            pixels[0, y] = stops[-1][1]
    return column.resize(size, Image.Resampling.BILINEAR)


def radial_glow(size: tuple[int, int], center: tuple[float, float], radius: float, color: tuple[int, int, int]) -> Image.Image:
    """在 size 画布上叠一团柔和光晕，返回叠好的 RGB 图。"""
    layer = Image.new("L", size, 0)
    draw = ImageDraw.Draw(layer)
    steps = 32
    for step in range(steps + 1):
        ratio = step / steps
        current = radius * (1 - ratio)
        alpha = int(96 * ratio ** 1.7)
        if alpha <= 0:
            continue
        box = [center[0] - current, center[1] - current, center[0] + current, center[1] + current]
        draw.ellipse(box, fill=alpha)
    layer = layer.filter(ImageFilter.GaussianBlur(radius * 0.12))
    return layer, color


def compose_glow(base: Image.Image, size, center, radius, color) -> Image.Image:
    layer, glow_color = radial_glow(size, center, radius, color)
    return Image.composite(Image.new("RGB", size, glow_color), base, layer)


def draw_grid(image: Image.Image, step: int, alpha: int, color: tuple[int, int, int] = ACCENT) -> Image.Image:
    width, height = image.size
    overlay = Image.new("RGBA", image.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    for x in range(0, width, step):
        draw.line([(x, 0), (x, height)], fill=(*color, alpha), width=1)
    for y in range(0, height, step):
        draw.line([(0, y), (width, y)], fill=(*color, alpha), width=1)
    return Image.alpha_composite(image.convert("RGBA"), overlay).convert("RGB")


def draw_stars(image: Image.Image, count: int, seed: int = 20261212, bottom_margin: int = 0) -> Image.Image:
    width, height = image.size
    rng = random.Random(seed)
    overlay = Image.new("RGBA", image.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    for _ in range(count):
        x = rng.uniform(2, width - 2)
        y = rng.uniform(2, height - bottom_margin)
        radius = rng.choice([0.5, 0.5, 0.7, 0.9])
        alpha = rng.randint(40, 120)
        draw.ellipse([x - radius, y - radius, x + radius, y + radius], fill=(255, 255, 255, alpha))
    return Image.alpha_composite(image.convert("RGBA"), overlay).convert("RGB")


def vignette(image: Image.Image, strength: float = 0.55) -> Image.Image:
    width, height = image.size
    mask = Image.new("L", (width, height), 0)
    draw = ImageDraw.Draw(mask)
    inset_x = width * 0.16
    inset_y = height * 0.12
    draw.ellipse([-inset_x, -inset_y, width + inset_x, height + inset_y], fill=int(255 * strength))
    mask = mask.filter(ImageFilter.GaussianBlur(max(width, height) * 0.12))
    dark = Image.new("RGB", image.size, (4, 4, 8))
    return Image.composite(image, dark, mask)


def paste_icon(image: Image.Image, size: int, center: tuple[int, int]) -> Image.Image:
    icon = Image.open(ICON)
    icon.size = (256, 256) if (256, 256) in icon.info.get("sizes", set()) else (64, 64)
    icon = icon.convert("RGBA").resize((size, size), Image.Resampling.LANCZOS)
    left = round(center[0] - size / 2)
    top = round(center[1] - size / 2)
    image.paste(icon, (left, top), icon)
    return image


def draw_tracked(
    draw: ImageDraw.ImageDraw,
    center: tuple[float, float],
    text: str,
    font: ImageFont.FreeTypeFont,
    fill: tuple[int, int, int],
    tracking: float = 0.0,
) -> None:
    widths = [draw.textlength(char, font=font) for char in text]
    total = sum(widths) + tracking * max(len(text) - 1, 0)
    x = center[0] - total / 2
    for char, width in zip(text, widths):
        draw.text((x, center[1]), char, font=font, fill=fill, anchor="lm")
        x += width + tracking


def make_large() -> Image.Image:
    size = LARGE_SIZE
    image = vertical_gradient(size, [(0.0, BG_TOP), (0.55, BG_MID), (1.0, BG_BOTTOM)])
    image = compose_glow(image, size, (150, 8), 150, VIOLET)
    image = compose_glow(image, size, (0, 300), 150, BLUE)
    image = draw_grid(image, 18, 12)
    image = draw_stars(image, 46, bottom_margin=46)
    image = vignette(image, 0.6)

    image = paste_icon(image, 62, (size[0] // 2, 86))

    draw = ImageDraw.Draw(image)

    # 标语条：细横线 + 字标
    title_font = load_font([FONT_BOLD, FONT_REGULAR], 26)
    if title_font:
        draw_tracked(draw, (size[0] / 2, 146), "Zgent", title_font, (240, 244, 255), tracking=1.4)

    line_y = 170
    draw.line([(62, line_y), (102, line_y)], fill=ACCENT, width=1)

    cjk_bold = load_font([FONT_CJK_BOLD, FONT_CJK], 12)
    cjk_regular = load_font([FONT_CJK, FONT_CJK_BOLD], 11)
    if cjk_bold and cjk_regular:
        draw.text((size[0] / 2, 190), "本地优先的 AI 工作台", font=cjk_bold, fill=(186, 195, 220), anchor="mm")
        draw.text((size[0] / 2, 210), "小模型也能跑长任务", font=cjk_regular, fill=(128, 138, 166), anchor="mm")
    else:
        small = load_font([FONT_REGULAR, FONT_BOLD], 9)
        if small:
            draw_tracked(draw, (size[0] / 2, 190), "LOCAL-FIRST AI WORKBENCH", small, (150, 160, 190), tracking=0.8)
            draw_tracked(draw, (size[0] / 2, 208), "SMALL MODELS, LONG TASKS", small, (110, 120, 148), tracking=0.8)

    # 页脚印一行极淡的标识，避免底部大片空白
    footer = load_font([FONT_REGULAR, FONT_BOLD], 8)
    if footer:
        draw_tracked(draw, (size[0] / 2, 288), "DESKTOP EDITION", footer, (92, 100, 126), tracking=1.8)
    return image


def make_small() -> Image.Image:
    size = SMALL_SIZE
    image = vertical_gradient(size, [(0.0, (16, 18, 34)), (1.0, (9, 10, 16))])
    image = compose_glow(image, size, (46, 6), 46, VIOLET)
    image = draw_grid(image, 10, 10)
    fill = Image.new("RGB", size, BG_BOTTOM)
    mask = Image.new("L", size, 0)
    draw = ImageDraw.Draw(mask)
    draw.rounded_rectangle([0, 0, size[0] - 1, size[1] - 1], radius=8, fill=255)
    image = Image.composite(image, fill, mask)
    image = paste_icon(image, 34, (size[0] // 2, size[1] // 2))
    return image


def main() -> int:
    ASSETS.mkdir(parents=True, exist_ok=True)
    large = make_large()
    small = make_small()
    large_path = ASSETS / "wizard-large.bmp"
    small_path = ASSETS / "wizard-small.bmp"
    large.save(large_path, "BMP")
    small.save(small_path, "BMP")
    for path in (large_path, small_path):
        with Image.open(path) as check:
            print(f"{path.relative_to(ROOT)}  {check.size[0]}x{check.size[1]}  {path.stat().st_size} 字节")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
