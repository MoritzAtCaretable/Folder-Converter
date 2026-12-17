"""
image_shrink — make images take less space.

Re-encodes an image as WebP, AVIF, JPG or PNG at one of three levels, can cap
its resolution and drop metadata (EXIF, GPS, XMP — the colour profile and the
orientation are kept). Nothing here writes files: shrink() returns the new
bytes, or none when the original is already the smallest.

imagequant (palette PNGs) and mozjpeg-lossless-optimization (lossless JPG
optimisation) are optional; without them those steps fall back to Pillow.
"""

import io
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageOps, features

try:
    import imagequant
except ImportError:
    imagequant = None
try:
    import mozjpeg_lossless_optimization as mozjpeg
except ImportError:
    mozjpeg = None

Image.MAX_IMAGE_PIXELS = None
try:
    AVIF_OK = features.check("avif")                  # Pillow >= 11.3
except Exception:
    AVIF_OK = False

# Quality per format and level. None = lossless; PNG takes imagequant's
# (min, max) quality for the 256-colour palette.
LEVELS = {
    "lossless": {"webp": None, "avif": None, "jpg": None, "png": None},
    "balanced": {"webp": 80, "avif": 60, "jpg": 82, "png": (65, 90)},
    "strong": {"webp": 65, "avif": 45, "jpg": 70, "png": (40, 75)},
}
FORMATS = ["webp", "avif", "keep", "smallest"]
MAX_EDGES = ["0", "3840", "2560", "1920", "1280"]

EXT_ALIASES = {"jpeg": "jpg", "tif": "tiff"}
DEEP_MODES = ("I;16", "I;16B", "I;16L", "I", "F")          # more than 8 bit per channel
PNG_MODES = ("1", "L", "LA", "P", "RGB", "RGBA") + DEEP_MODES
ORIENTATION = 0x0112


@dataclass
class Result:
    data: bytes | None      # None: keep the original, nothing smaller came out
    ext: str                # extension of the result, without the dot
    note: str               # what was done, for the log
    size: tuple             # (width, height) of the result


def _save(img, fmt, **options):
    buf = io.BytesIO()
    img.save(buf, fmt, **{k: v for k, v in options.items() if v is not None})
    return buf.getvalue()


def _has_alpha(im):
    """True only if some pixel is actually (partly) transparent."""
    if im.mode in ("RGBA", "LA", "PA") or (im.mode == "P" and "transparency" in im.info):
        return im.convert("RGBA").getchannel("A").getextrema()[0] < 255
    return False


def _working_copy(im, max_edge):
    """8-bit RGB/RGBA/L copy, shrunk to max_edge. Returns (image, alpha, resized)."""
    if im.mode in DEEP_MODES:
        im = im.point(lambda v: v * (1 / 256)).convert("L")
    alpha = _has_alpha(im)
    work = im.convert("RGBA" if alpha else "L" if im.mode in ("1", "L", "LA") else "RGB")
    resized = bool(max_edge) and max(work.size) > max_edge
    if resized:
        work.thumbnail((max_edge, max_edge), Image.LANCZOS)
    return work, alpha, resized


def _webp(img, quality, meta):
    img = img if img.mode in ("RGB", "RGBA") else img.convert("RGB")
    if quality is None:
        # method 6 is ~8× slower in lossless mode for the same size
        return _save(img, "WEBP", lossless=True, quality=100, method=5, **meta), "webp", "WebP verlustfrei"
    return _save(img, "WEBP", quality=quality, method=6, **meta), "webp", f"WebP Q{quality}"


def _avif(img, quality, meta):
    img = img if img.mode in ("RGB", "RGBA") else img.convert("RGB")
    return _save(img, "AVIF", quality=quality, **meta), "avif", f"AVIF Q{quality}"


def _jpg(img, quality, meta):
    if img.mode == "RGBA":
        return None                                   # JPG has no transparency
    data = _save(img, "JPEG", quality=quality, optimize=True, progressive=True, **meta)
    if mozjpeg is not None:
        data = mozjpeg.optimize(data, mozjpeg.COPY_MARKERS.ALL)
    return data, "jpg", f"JPG Q{quality}"


def _jpg_lossless(raw, orientation, strip):
    """Same pixels, better packed (MozJPEG). Stripping keeps only the colour
    profile and writes the orientation back, so photos don't end up sideways."""
    if mozjpeg is None:
        return None
    if not strip:
        return mozjpeg.optimize(raw, mozjpeg.COPY_MARKERS.ALL), "jpg", "JPG verlustfrei optimiert"
    data = mozjpeg.optimize(raw, mozjpeg.COPY_MARKERS.ICC)
    if orientation not in (None, 1):
        exif = Image.Exif()
        exif[ORIENTATION] = orientation
        payload = exif.tobytes()
        if not payload.startswith(b"Exif\x00\x00"):
            payload = b"Exif\x00\x00" + payload
        segment = b"\xff\xe1" + (len(payload) + 2).to_bytes(2, "big") + payload
        pos = 2
        if data[2:4] == b"\xff\xe0":                  # keep the JFIF header first
            pos = 4 + int.from_bytes(data[4:6], "big")
        data = data[:pos] + segment + data[pos:]
    return data, "jpg", "JPG verlustfrei optimiert"


def _png(img, quality, meta, original=None):
    """Palette PNG (256 colours, keeps transparency) when imagequant reaches the
    quality range, otherwise lossless."""
    if quality is not None and imagequant is not None:
        try:
            palette = imagequant.quantize_pil_image(img.convert("RGBA"), min_quality=quality[0],
                                                    max_quality=quality[1])
            return _save(palette, "PNG", optimize=True, **meta), "png", "PNG 256 Farben"
        except RuntimeError:
            pass                                      # quality not reachable
    return _save(original or img, "PNG", optimize=True, **meta), "png", "PNG verlustfrei"


def shrink(path, level="balanced", fmt="webp", max_edge=0, strip=True):
    """Smallest encoding of the image at `path` for the given level and format
    choice ("webp", "avif", "keep" or "smallest")."""
    path = Path(path)
    raw = path.read_bytes()
    ext = path.suffix.lower().lstrip(".")
    ext = EXT_ALIASES.get(ext, ext)
    q = LEVELS[level]

    im = Image.open(io.BytesIO(raw))
    if getattr(im, "n_frames", 1) > 1:
        return Result(None, ext, "animiert bzw. mehrseitig — unverändert", im.size)
    im.load()
    icc = im.info.get("icc_profile")
    orientation = im.getexif().get(ORIENTATION, 1)
    upright = ImageOps.exif_transpose(im)
    exif = None
    if not strip:
        ex = upright.getexif()
        ex.pop(ORIENTATION, None)                     # pixels are upright now
        exif = ex.tobytes() if len(ex) else None
    meta = {"icc_profile": icc, "exif": exif}
    work, alpha, resized = _working_copy(upright, int(max_edge or 0))
    lossless = level == "lossless"

    wanted = {"webp": ["webp"], "avif": ["avif"], "keep": ["keep"],
              "smallest": ["webp", "avif", "keep"]}[fmt]
    if lossless and upright.mode in DEEP_MODES:
        wanted = ["keep"]                             # only PNG keeps 16 bit exactly
    cands = []
    if "webp" in wanted or ("avif" in wanted and fmt == "avif" and (lossless or not AVIF_OK)):
        cands.append(_webp(work, q["webp"], meta))    # AVIF can't do lossless (or is missing)
    if "avif" in wanted and not lossless and AVIF_OK:
        cands.append(_avif(work, q["avif"], meta))
    if "keep" in wanted:
        if ext == "jpg":
            if lossless and not resized:
                cands.append(_jpg_lossless(raw, orientation, strip))
            else:
                cands.append(_jpg(work, q["jpg"] or 92, meta))
        elif ext == "webp":
            cands.append(_webp(work, q["webp"], meta))
        elif ext == "avif" and not lossless and AVIF_OK:
            cands.append(_avif(work, q["avif"], meta))
        elif ext != "avif":                           # png, bmp, tiff -> PNG
            keep_mode = not resized and upright.mode in PNG_MODES
            cands.append(_png(work, q["png"], meta, upright if keep_mode else None))
    cands = [c for c in cands if c]
    if not cands:
        return Result(None, ext, "keine passende Kodierung — unverändert", upright.size)
    data, new_ext, note = min(cands, key=lambda c: len(c[0]))
    if len(data) >= len(raw):
        return Result(None, ext, f"bereits optimal ({note} wäre nicht kleiner)", upright.size)
    if resized:
        note += f", {work.size[0]}×{work.size[1]} px"
    return Result(data, new_ext, note, work.size)
