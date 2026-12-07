"""Safe product photo uploads.

Never trusts the file name, extension or content type sent by the browser:
1. size limit, 2. Pillow must recognise it as JPG/PNG/WebP, 3. pixel limit,
4. re-encode to WebP (this drops EXIF/GPS metadata and any hidden payload),
5. save under a random name. Two sizes: large (detail page) and small (cards).
"""

import secrets
import warnings
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageOps

from app.config import BASE_DIR

UPLOAD_DIR = BASE_DIR / "static" / "uploads"
MAX_BYTES = 5 * 1024 * 1024          # 5 MB
MAX_PIXELS = 40_000_000              # stops "decompression bomb" images
ALLOWED_FORMATS = {"JPEG", "PNG", "WEBP"}
LARGE_SIZE = 1200
SMALL_SIZE = 480


class ImageError(Exception):
    pass


def save_product_image(data: bytes) -> str:
    """Check, clean and save an image. Returns the base name (no extension)."""
    if not data:
        raise ImageError("No file was uploaded.")
    if len(data) > MAX_BYTES:
        raise ImageError("Image is too large (maximum 5 MB).")

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(data)) as probe:
                if probe.format not in ALLOWED_FORMATS:
                    raise ImageError("Only JPG, PNG or WebP images are allowed.")
                if probe.width * probe.height > MAX_PIXELS:
                    raise ImageError("Image has too many pixels.")
                probe.verify()  # checks the file structure
            # verify() leaves the image unusable, so open it again to read pixels.
            with Image.open(BytesIO(data)) as img:
                img.load()
                img = ImageOps.exif_transpose(img)  # keep photos upright
                img = img.convert("RGBA" if img.mode in ("RGBA", "LA", "P") else "RGB")
    except ImageError:
        raise
    except Exception:
        raise ImageError("This file is not a valid image.")

    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    name = secrets.token_hex(16)
    for suffix, size in (("", LARGE_SIZE), ("-sm", SMALL_SIZE)):
        copy = img.copy()
        copy.thumbnail((size, size))
        # Saving fresh pixels as WebP writes no EXIF or other metadata.
        copy.save(UPLOAD_DIR / f"{name}{suffix}.webp", "WEBP", quality=82, method=4)
    return name


def delete_product_image(name: str | None) -> None:
    if not name or not all(ch in "0123456789abcdef" for ch in name):
        return
    for suffix in ("", "-sm"):
        path: Path = UPLOAD_DIR / f"{name}{suffix}.webp"
        path.unlink(missing_ok=True)
