"""Turns a file into pages of phrases with positions: straight from a digital PDF, or by OCR from a picture.

A phrase is {"t": text, "x0","y0","x1","y1": 0..1 of the page, "page": 1.., "conf": 0..1}.
"""
import io
import logging
import math
import threading

from PIL import Image, ImageOps

from .. import config, pdf
from .fields import printable

DPI = 150
MOST_PIXELS = 50_000_000       # a small file can unfold into a picture that fills the memory
LEAST_SIDE, MOST_STRETCH = 32, 25      # thinner than this is a line, not a page
log = logging.getLogger("reader.page")
_ocr = None
_ocr_lock = threading.Lock()


class BadFile(Exception):
    """The upload can't be used. The message is shown to the person."""


def kind(data):
    if data[:1024].lstrip().startswith(b"%PDF"):
        return "application/pdf"
    if data.startswith(b"\x89PNG"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    return None


def pictures(data):
    """Page images, for the screen, for OCR and for the AI. Raises BadFile."""
    mime = kind(data)
    if not mime:
        raise BadFile("This isn't a PDF or a photo (JPG or PNG).")
    if len(data) > config.MAX_BYTES:
        raise BadFile("The file is larger than 4 MB.")
    if mime != "application/pdf":
        try:
            image = Image.open(io.BytesIO(data))
            if image.format == "JPEG":
                image.draft("RGB", (2000, 2000))        # big phone photos are opened at a smaller size, which needs far less memory
            if image.width * image.height > MOST_PIXELS:
                raise BadFile("The photo has too many pixels to open safely. Please send a smaller one.")
            image = ImageOps.exif_transpose(image).convert("RGB")
        except BadFile:
            raise
        except Exception:
            raise BadFile("The photo couldn't be opened.") from None
        image.thumbnail((2000, 2000))
        if not _readable(image):
            raise BadFile("The photo is too small to read.")
        return [image]
    try:
        many = pdf.pages(data)
        if not 1 <= many <= config.MAX_PAGES:
            raise BadFile(f"The PDF has {many} pages. We accept up to {config.MAX_PAGES}.")
        return pdf.draw(data, DPI, longest=2400)
    except pdf.CantOpen as error:
        raise BadFile("The PDF is too complex to open safely." if error.slow else "The PDF couldn't be opened. It may be damaged or password-protected.") from None


def _readable(image):
    return min(image.size) >= LEAST_SIDE and max(image.size) <= min(image.size) * MOST_STRETCH


def from_text(data):
    """Phrases from a digital PDF's own text. An empty list means the PDF is only a picture. Raises pdf.CantOpen."""
    phrases = []
    for page in pdf.words(data, config.MAX_PAGES):
        number, (left, top, right, bottom) = page["number"], page["bbox"]
        width, height = right - left, bottom - top
        if width <= 0 or height <= 0:
            raise pdf.CantOpen()
        for w in page["words"]:
            w["text"] = printable(w["text"])
        for w in sorted(page["words"], key=lambda w: (round(w["bottom"]), w["x0"])):
            size = w["bottom"] - w["top"]
            last = phrases[-1] if phrases and phrases[-1]["page"] == number else None
            same = last and abs(last["_b"] - w["bottom"]) < size * .35 and -1 < w["x0"] - last["_r"] < size * .75
            if same:
                last["t"] += " " + w["text"]
                last["x1"], last["_r"] = (w["x1"] - left) / width, w["x1"]
                last["y0"] = min(last["y0"], (w["top"] - top) / height)
            else:
                phrases.append({"t": w["text"], "page": number, "conf": 1.0, "_r": w["x1"], "_b": w["bottom"],
                                "x0": (w["x0"] - left) / width, "x1": (w["x1"] - left) / width,
                                "y0": (w["top"] - top) / height, "y1": (w["bottom"] - top) / height})
    for p in phrases:
        del p["_r"], p["_b"]
    return phrases


def _engine():
    global _ocr
    with _ocr_lock:
        if _ocr is None:
            logging.getLogger("RapidOCR").setLevel(logging.ERROR)
            from rapidocr import RapidOCR
            _ocr = RapidOCR()
            logging.getLogger("RapidOCR").setLevel(logging.ERROR)
    return _ocr


def from_ocr(images):
    """Phrases read from page pictures by OCR, free and on our own server."""
    import numpy as np
    phrases = []
    engine = _engine()
    for number, image in enumerate(images, 1):
        if not _readable(image):
            continue
        try:
            with _ocr_lock:
                result = engine(np.asarray(image)[:, :, ::-1])
        except Exception:                       # an odd picture the library can't handle: nothing was read on it
            log.exception("OCR failed on a page")
            continue
        if result is None or result.boxes is None:
            continue
        width, height = image.size
        boxes = [[(float(x), float(y)) for x, y in box] for box in result.boxes]
        # Straighten: scans are a little tilted, which would split one printed row into several.
        slopes = sorted(math.atan2(b[1][1] - b[0][1], b[1][0] - b[0][0]) for b in boxes if b[1][0] - b[0][0] > width * .08)
        tilt = slopes[len(slopes) // 2] if slopes else 0.0
        for box, text, conf in zip(boxes, result.txts, result.scores):
            xs, ys = [p[0] for p in box], [p[1] for p in box]
            row = (sum(ys) / 4 - math.tan(tilt) * sum(xs) / 4) / height
            phrases.append({"t": printable(text).strip(), "page": number, "conf": round(float(conf), 3), "row": row,
                            "x0": min(xs) / width, "x1": max(xs) / width, "y0": min(ys) / height, "y1": max(ys) / height})
    return phrases
