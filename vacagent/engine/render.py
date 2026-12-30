"""Rendu d'une page PDF en mémoire, depuis les octets déjà vérifiés."""

import ctypes as c
import math
import sys
from contextlib import ExitStack
from ctypes.util import find_library

from PIL import Image


def render_page(data: bytes, index: int, edge: int) -> Image.Image:
    if sys.platform == "darwin":
        return _quartz(data, index, edge)

    import pypdfium2 as pdfium

    with pdfium.PdfDocument(data) as document:
        page = document[index]
        scale = edge / max(page.get_size())
        bitmap = page.render(scale=scale)
        try:
            return bitmap.to_pil().convert("RGB")
        finally:
            bitmap.close()
            page.close()


class _Rect(c.Structure):
    _fields_ = [(name, c.c_double) for name in ("x", "y", "width", "height")]


class _Transform(c.Structure):
    _fields_ = [(name, c.c_double) for name in ("a", "b", "c", "d", "tx", "ty")]


def _quartz(data: bytes, index: int, edge: int) -> Image.Image:
    """CoreGraphics applique la rotation et la zone visible de la page, y compris les calques."""
    cg = c.CDLL(find_library("CoreGraphics"))
    ptr, size = c.c_void_p, c.c_size_t

    def bind(name, result, *args):
        function = getattr(cg, name)
        function.restype, function.argtypes = result, args
        return function

    with ExitStack() as stack:

        def owned(handle, release):
            if not handle:
                raise ValueError("Échec du rendu PDF.")
            stack.callback(bind(release, None, ptr), handle)
            return handle

        provider = owned(
            bind("CGDataProviderCreateWithData", ptr, ptr, c.c_char_p, size, ptr)(
                None, data, len(data), None
            ),
            "CGDataProviderRelease",
        )
        document = owned(
            bind("CGPDFDocumentCreateWithProvider", ptr, ptr)(provider), "CGPDFDocumentRelease"
        )
        page = bind("CGPDFDocumentGetPage", ptr, ptr, size)(document, index + 1)
        if not page:
            raise ValueError("Page PDF absente.")
        crop_box = 1  # kCGPDFCropBox
        box = bind("CGPDFPageGetBoxRect", _Rect, ptr, c.c_int)(page, crop_box)
        width, height = box.width, box.height
        if not all(math.isfinite(x) and x > 0 for x in (width, height)):
            raise ValueError("Dimensions PDF invalides.")
        if bind("CGPDFPageGetRotationAngle", c.c_int, ptr)(page) % 180:
            width, height = height, width
        longest = max(width, height)
        w, h = (max(1, round(d / longest * edge)) for d in (width, height))
        pixels = c.create_string_buffer(w * h * 4)
        c.memset(pixels, 255, len(pixels))
        rgb = owned(bind("CGColorSpaceCreateDeviceRGB", ptr)(), "CGColorSpaceRelease")
        context = owned(
            bind("CGBitmapContextCreate", ptr, ptr, size, size, size, size, ptr, c.c_uint)(
                pixels,
                w,
                h,
                8,
                4 * w,
                rgb,
                5,  # kCGImageAlphaNoneSkipLast, RGBX
            ),
            "CGContextRelease",
        )
        # CGPDFPageGetDrawingTransform ne grossit pas les pages de petite taille.
        bind("CGContextScaleCTM", None, ptr, c.c_double, c.c_double)(context, w / width, h / height)
        transform = bind(
            "CGPDFPageGetDrawingTransform", _Transform, ptr, c.c_int, _Rect, c.c_int, c.c_bool
        )(page, crop_box, _Rect(0, 0, width, height), 0, True)
        bind("CGContextConcatCTM", None, ptr, _Transform)(context, transform)
        bind("CGContextDrawPDFPage", None, ptr, ptr)(context, page)
        return Image.frombytes("RGB", (w, h), pixels.raw, "raw", "RGBX")
