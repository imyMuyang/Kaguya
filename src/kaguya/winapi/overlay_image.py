"""Prepare a local image for the layered privacy overlay.

Kept separate from ``overlay.py`` so the pure-Pillow part can be unit tested
without creating a window. The output is top-down 32bpp BGRA bytes, ready to
be copied into a DIB section for ``UpdateLayeredWindow``.
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageOps

IMAGE_MODES = ("cover", "center", "stretch")


class ImageError(Exception):
    """The configured image cannot be used for the privacy screen."""


def resolve_image_path(value: str, base_dir: Path) -> Path | None:
    """Resolve a configured image path; relative paths are under *base_dir*."""
    if not value or not value.strip():
        return None
    path = Path(value.strip()).expanduser()
    if not path.is_absolute():
        path = base_dir / path
    return path if path.is_file() else None


def prepare_image(path: Path, size: tuple[int, int], mode: str) -> bytes:
    """Return exactly width*height*4 BGRA bytes, or raise ``ImageError``.

    ``cover`` fills the screen and crops the overflow (aspect preserved),
    ``center`` keeps the natural size on a black canvas, and ``stretch``
    ignores the aspect ratio. Every pixel is forced opaque so a transparent
    PNG can never leak the desktop through the privacy screen.
    """
    width, height = size
    if width <= 0 or height <= 0:
        raise ImageError(f"invalid overlay size {size}")
    if mode not in IMAGE_MODES:
        raise ImageError(f"unknown image mode {mode!r}")

    try:
        with Image.open(path) as source:
            img = source.convert("RGBA")
    except Exception as exc:
        raise ImageError(f"cannot open {path}: {exc}") from exc

    # Flatten onto opaque black: an alpha<255 pixel would show the real
    # desktop underneath, defeating the whole point of the privacy screen.
    opaque = Image.new("RGBA", img.size, (0, 0, 0, 255))
    opaque.alpha_composite(img)
    img = opaque

    try:
        if mode == "cover":
            img = ImageOps.fit(img, size, method=Image.Resampling.LANCZOS)
        elif mode == "stretch":
            img = img.resize(size, Image.Resampling.LANCZOS)
        else:  # center: keep aspect, shrink only when larger than the screen
            fitted = img.copy()
            fitted.thumbnail(size, Image.Resampling.LANCZOS)
            img = Image.new("RGBA", size, (0, 0, 0, 255))
            img.paste(fitted, ((width - fitted.width) // 2, (height - fitted.height) // 2))
        # Pillow 12 no longer supports RGBA->BGRA convert(), so swap R/B
        # bytes directly. Windows 32bpp BI_RGB is BGRA on little-endian x86.
        bgra = bytearray(img.tobytes())
        bgra[0::4], bgra[2::4] = bgra[2::4], bgra[0::4]
        return bytes(bgra)
    except Exception as exc:
        raise ImageError(f"cannot prepare {path}: {exc}") from exc
