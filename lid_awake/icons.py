"""Dibuja el portátil de la bandeja: gris en reposo, verde mientras el modo está activo."""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw


def image(active: bool) -> Image.Image:
    """Badge cuadrado, verde si está activo y gris si no, con un portátil blanco."""
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    badge = (22, 163, 74, 255) if active else (37, 99, 235, 255)
    draw.rounded_rectangle((2, 2, 62, 62), radius=14, fill=badge)
    draw.rounded_rectangle((16, 14, 48, 36), radius=3, outline=(255, 255, 255, 255), width=3)
    draw.rounded_rectangle((12, 36, 52, 46), radius=3, fill=(255, 255, 255, 255))
    if active:
        draw.ellipse((46, 6, 58, 18), fill=(250, 204, 21, 255))
    return img


def save_ico(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    image(active=True).save(path, format="ICO", sizes=[(16, 16), (32, 32), (48, 48), (64, 64)])
