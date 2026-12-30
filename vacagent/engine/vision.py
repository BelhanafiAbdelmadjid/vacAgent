"""Images locales à taille bornée. Aucun original, EXIF ou aperçu n'est écrit sur disque."""

import base64
import io
from dataclasses import dataclass, field

from PIL import Image, ImageOps, UnidentifiedImageError
from pillow_heif import register_heif_opener

from .render import render_page

register_heif_opener()
FORMATS = ("JPEG", "PNG", "WEBP", "GIF", "TIFF", "BMP", "HEIF", "AVIF")
MAX_PIXELS = 52_000_000
MAX_EDGE = 1800


class UnsupportedImage(ValueError):
    pass


def image_format(data: bytes) -> str | None:
    try:
        with Image.open(io.BytesIO(data), formats=FORMATS) as image:
            if image.width * image.height > MAX_PIXELS:
                raise UnsupportedImage("Image trop volumineuse (plus de 52 mégapixels).")
            if getattr(image, "is_animated", False) or getattr(image, "n_frames", 1) != 1:
                raise UnsupportedImage("Image animée ou multipage, lecture incomplète.")
            return image.format
    except UnidentifiedImageError:
        return None


@dataclass(frozen=True)
class Visual:
    data: bytes = field(repr=False)
    page: int | None = None

    def data_url(self) -> str:
        if self.page is None:
            with Image.open(io.BytesIO(self.data), formats=FORMATS) as original:
                original.thumbnail((MAX_EDGE, MAX_EDGE), Image.Resampling.LANCZOS)
                image = ImageOps.exif_transpose(original)
        else:
            image = render_page(self.data, self.page, MAX_EDGE)
        # Recomposer les pixels sur fond blanc retire également EXIF, GPS et commentaires.
        with image, io.BytesIO() as output:
            rgb = Image.new("RGB", image.size, "white")
            if image.has_transparency_data:
                rgba = image.convert("RGBA")
                rgb.paste(rgba, mask=rgba.getchannel("A"))
            else:
                rgb.paste(image)
            rgb.save(output, format="JPEG", quality=92, subsampling=0)
            return "data:image/jpeg;base64," + base64.b64encode(output.getvalue()).decode("ascii")
