"""Minimalist luxury brand visual generator for UMA Men's Fashion.

Strictly follows the UMA color palette:
- Primary Background: #FFFFFF
- Primary Brand Navy: #142C50
- Accent Turquoise:   #32B8B5
- Secondary Surface:  #F3F5F7
"""

from __future__ import annotations

from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

COLOR_WHITE = "#FFFFFF"
COLOR_NAVY = "#142C50"
COLOR_TEAL = "#32B8B5"
COLOR_LIGHT_GRAY = "#F3F5F7"


def _load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = [
        "C:/Windows/Fonts/segoeuib.ttf" if bold else "C:/Windows/Fonts/segoeui.ttf",
        "C:/Windows/Fonts/arialbd.ttf" if bold else "C:/Windows/Fonts/arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
        if bold
        else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ]
    for path in candidates:
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, size=size)
            except Exception:
                continue
    return ImageFont.load_default()


def ensure_welcome_banner(output_dir: Path) -> Path:
    """Generate the minimalist UMA welcome banner if not yet present."""
    output_dir.mkdir(parents=True, exist_ok=True)
    banner_path = output_dir / "uma_welcome_banner.png"
    if banner_path.exists():
        return banner_path

    width, height = 1200, 640
    img = Image.new("RGB", (width, height), COLOR_NAVY)
    draw = ImageDraw.Draw(img)

    # Subtle minimalist geometric frame in UMA Light Gray & Turquoise accent
    margin = 44
    draw.rectangle(
        [margin, margin, width - margin, height - margin],
        outline=COLOR_LIGHT_GRAY,
        width=2,
    )
    # Clean turquoise architectural accent bar
    bar_w = 120
    bar_x = (width - bar_w) // 2
    draw.rectangle([bar_x, 160, bar_x + bar_w, 166], fill=COLOR_TEAL)

    font_brand = _load_font(128, bold=True)
    font_sub = _load_font(28, bold=False)
    font_slogan = _load_font(32, bold=True)

    # Center "U M A"
    brand_text = "U M A"
    bbox = draw.textbbox((0, 0), brand_text, font=font_brand)
    tw = bbox[2] - bbox[0]
    draw.text(((width - tw) // 2, 200), brand_text, fill=COLOR_WHITE, font=font_brand)

    # Center "MEN'S FASHION"
    sub_text = "M E N ' S   F A S H I O N"
    sbbox = draw.textbbox((0, 0), sub_text, font=font_sub)
    stw = sbbox[2] - sbbox[0]
    draw.text(((width - stw) // 2, 365), sub_text, fill=COLOR_LIGHT_GRAY, font=font_sub)

    # Divider
    draw.rectangle([bar_x + 20, 430, bar_x + bar_w - 20, 433], fill=COLOR_TEAL)

    # Slogan
    slogan = "STYLE IS A STATEMENT."
    slbbox = draw.textbbox((0, 0), slogan, font=font_slogan)
    slw = slbbox[2] - slbbox[0]
    draw.text(((width - slw) // 2, 462), slogan, fill=COLOR_TEAL, font=font_slogan)

    img.save(banner_path, format="PNG", optimize=True)
    return banner_path
