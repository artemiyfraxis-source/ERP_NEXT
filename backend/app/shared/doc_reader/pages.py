"""The pages of a document as the model reads them best (moved here from the warehouse's `receipt_ocr` and
`receipt_llm`, 26.10.2026 — Артемий's rendering and upright turn; both re-export it).

A PDF is rasterised by `pdftoppm` (poppler-utils) at 300 dpi, up to PAGES pages; a JPG / PNG is the page itself. Each
page is turned upright — a model reading an upside-down УПД made its lines up (26.10): tesseract's orientation
detection first, else the turn that reads the most Russian words — and sent as ONE grayscale JPEG, long side 2400 px,
quality 85 (measured: ~6k tokens a page). Both programs are installed in the server image (Dockerfile); where
pdftoppm is missing, OcrUnavailable; without tesseract a page goes as it lies. A program that fails or runs past its
timeout gives nothing. Tesseract's own text (the fallback reading of a page) stays with the warehouse.

A page is measured before it is drawn: one that would take more than PIXELS_MAX at 300 dpi (`pdfinfo`, of the same
poppler-utils) is drawn at a lower resolution, the others as usual; a picture over PIXELS_MAX is PictureTooLarge.

What went wrong with a program is heard by `watch`: the callers get «nothing», the one who asks why gets the reason."""

from __future__ import annotations

import math
import re
import shutil
import subprocess
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from io import BytesIO
from pathlib import Path

DPI = 300
PAGES = 10
TIMEOUT = 60  # seconds per program call
LANGUAGES = "rus+eng"
PAGE_SEGMENTATION = "6"  # one uniform block of text: a УПД is a form, its lines read best kept together
IMAGE_SUFFIXES = {"image/jpeg": ".jpg", "image/png": ".png"}
PDF = "application/pdf"
PICTURE_FORMATS = ("JPEG", "PNG")  # the only decoders Pillow may take for an uploaded picture
PIXELS_MAX = 178_000_000  # what Pillow itself still opens; A4 at 300 dpi is 8.7 million, A0 — 140
# A УПД is a landscape form: on the warehouse flatbed it lies sideways (23.10). An upright page reads hundreds of
# Russian words; below this many the page is tried turned and the best reading wins.
UPRIGHT_WORDS = 40
LONG_SIDE = 2400
JPEG_QUALITY = 85
_WORD = re.compile(r"[А-Яа-яЁё]{4,}")


class OcrUnavailable(RuntimeError):
    """tesseract (or pdftoppm for a PDF) is not installed on this server."""


class TurnUnknown(OSError):
    """The time was over before it became clear how a page lies: a model would make up what stands on a sideways one."""


class PictureTooLarge(OSError):
    """A picture of more than PIXELS_MAX pixels (the reason in Russian). An OSError like Pillow's «cannot open»."""


def check_picture(content: bytes, limit: int = PIXELS_MAX) -> None:
    """PictureTooLarge — more than `limit` pixels by the picture's header, before anything is decoded. A picture that
    does not open is left to its reader."""
    from PIL import Image

    size = f"{len(content) / 1024 / 1024:.1f}".replace(".", ",")
    try:
        with Image.open(BytesIO(content), formats=PICTURE_FORMATS) as picture:
            width, height = picture.size
    except (Image.DecompressionBombError, Image.DecompressionBombWarning):
        raise PictureTooLarge(f"Картинка слишком большая: файл {size} МБ, точек больше {limit // 1_000_000} Мп — "
                              "уменьшите её и загрузите снова") from None
    except (OSError, ValueError, SyntaxError):
        return
    if width * height > limit:
        raise PictureTooLarge(f"Картинка {width}×{height} точек — больше {limit // 1_000_000} Мп: уменьшите её "
                              "и загрузите снова")


PROGRAM_MISSING, PROGRAM_FAILED, PROGRAM_TIMEOUT = "program_missing", "program_failed", "program_timeout"
OUT_OF_TIME = "no_time"
_ends: ContextVar[float | None] = ContextVar("doc_reader_programs_end", default=None)
_heard: ContextVar[list[tuple[str, str]] | None] = ContextVar("doc_reader_programs", default=None)


@contextmanager
def watch() -> Iterator[list[tuple[str, str]]]:
    """(program, code) of every program that was missing, failed or ran past TIMEOUT inside the block, in this thread."""
    problems: list[tuple[str, str]] = []
    token = _heard.set(problems)
    try:
        yield problems
    finally:
        _heard.reset(token)


@contextmanager
def until(moment: float) -> Iterator[None]:
    """The programs started inside the block, in this thread, are cut at `moment` (time.monotonic), later ones not started.
    A block inside another ends no later than it."""
    outer = _ends.get()
    token = _ends.set(moment if outer is None else min(outer, moment))
    try:
        yield
    finally:
        _ends.reset(token)


def time_left() -> float:
    """Seconds a program may still take: TIMEOUT, less near the end of `until`."""
    ends = _ends.get()
    return TIMEOUT if ends is None else min(TIMEOUT, ends - time.monotonic())


def _tell(program: str, code: str) -> None:
    problems = _heard.get()
    if problems is not None:
        problems.append((Path(program).stem, code))


def _program(name: str) -> str:
    found = shutil.which(name)
    if not found:
        _tell(name, PROGRAM_MISSING)
        raise OcrUnavailable(name)
    return found


def _run(arguments: list[str], *, tell: bool = True) -> bytes | None:
    left = time_left()
    if left <= 0:
        _tell(arguments[0], OUT_OF_TIME)
        return None
    try:
        done = subprocess.run(arguments, capture_output=True, timeout=left, check=False)
    except subprocess.TimeoutExpired:
        _tell(arguments[0], PROGRAM_TIMEOUT if left >= TIMEOUT else OUT_OF_TIME)
        return None
    except OSError:
        _tell(arguments[0], PROGRAM_FAILED)
        return None
    if done.returncode != 0 and tell:
        _tell(arguments[0], PROGRAM_FAILED)
    return done.stdout if done.returncode == 0 else None


def _tesseract(tesseract: str, image: Path) -> str:
    out = _run([tesseract, str(image), "stdout", "-l", LANGUAGES, "--psm", PAGE_SEGMENTATION])
    return out.decode("utf-8", "replace") if out else ""


def _words(text: str) -> int:
    return len(_WORD.findall(text))


_MEDIA_BOX = re.compile(rb"^Page\s+\d+ MediaBox:\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)", re.MULTILINE)


def _resolutions(source: Path) -> list[int]:
    """DPI of each page to draw, or as much of it as keeps that page within PIXELS_MAX. No pdfinfo, or no answer from
    it — []."""
    pdfinfo = shutil.which("pdfinfo")
    out = _run([pdfinfo, "-box", "-f", "1", "-l", str(PAGES), str(source)]) if pdfinfo else None
    found = []
    for box in _MEDIA_BOX.findall(out or b""):
        try:
            left, bottom, right, top = map(float, box)
        except ValueError:
            return []
        pixels = abs(right - left) * abs(top - bottom) * (DPI / 72) ** 2
        found.append(DPI if pixels <= PIXELS_MAX else max(1, math.floor(DPI * math.sqrt(PIXELS_MAX / pixels))))
    return found


def _pdf_pages(content: bytes, folder: Path) -> list[Path]:
    pdftoppm = _program("pdftoppm")
    source = folder / "scan.pdf"
    source.write_bytes(content)
    resolutions = _resolutions(source)
    # Usually one call draws all the pages; with a page too large each is drawn on its own (the file names are the same).
    draws = ([(DPI, 1, PAGES)] if all(dpi == DPI for dpi in resolutions)
             else [(dpi, number, number) for number, dpi in enumerate(resolutions, start=1)])
    for dpi, first, last in draws:
        _run([pdftoppm, "-r", str(dpi), "-f", str(first), "-l", str(last), "-png", str(source), str(folder / "page")])
    return sorted(folder.glob("page*.png"))[:PAGES]


def page_images(content: bytes, kind: str | None, folder: Path) -> list[Path]:
    """The pages of a PDF (rasterised, up to PAGES) or the picture itself, as files in `folder`; [] — not a scan.
    OcrUnavailable — pdftoppm is missing for a PDF; PictureTooLarge."""
    if kind == PDF:
        return _pdf_pages(content, folder)
    if kind in IMAGE_SUFFIXES:
        check_picture(content)
        image = folder / f"scan{IMAGE_SUFFIXES[kind]}"
        image.write_bytes(content)
        return [image]
    return []


# Tesseract's orientation detection (`--psm 0`, osd.traineddata): «Rotate: 90» — turn the page 90° clockwise.
_ROTATE = re.compile(r"Rotate:\s*(\d+)")
_CONFIDENCE = re.compile(r"Orientation confidence:\s*([\d.]+)")
OSD_CONFIDENCE = 2.0
TURNS = (90, 270, 180)  # Pillow's counter-clockwise turns tried when the orientation is not detected


def _osd_turn(tesseract: str, image: Path) -> int | None:
    out = _run([tesseract, str(image), "stdout", "--psm", "0"], tell=False)  # «too few characters» is no failure
    text = out.decode("utf-8", "replace") if out else ""
    rotate, confidence = _ROTATE.search(text), _CONFIDENCE.search(text)
    if rotate is None or confidence is None or float(confidence[1]) < OSD_CONFIDENCE:
        return None
    return (360 - int(rotate[1])) % 360


def page_turn(image: Path) -> int:
    """How far to turn the page (Pillow degrees, counter-clockwise) for it to stand upright: a model reading an
    upside-down УПД makes its lines up (26.10). Tesseract's orientation detection first; when it is not sure, the
    turn (of 0 / 90 / 270 / 180) that reads the most Russian words. No tesseract — 0 (sent as it lies). TurnUnknown — the
    time of `until` ended first."""
    try:
        tesseract = _program("tesseract")
    except OcrUnavailable:
        return 0
    if time_left() <= 0:
        raise TurnUnknown(image.name)
    detected = _osd_turn(tesseract, image)
    if detected is not None:
        return detected
    best, best_words = 0, _words(_tesseract(tesseract, image))
    if best_words >= UPRIGHT_WORDS:
        return 0
    from PIL import Image  # only a page of unknown orientation needs it

    for angle in TURNS:
        turned = image.with_name(f"{image.stem}-t{angle}.png")
        try:
            with Image.open(image, formats=PICTURE_FORMATS) as picture:
                picture.rotate(angle, expand=True).save(turned)
        except OSError:
            return best
        words = _words(_tesseract(tesseract, turned))
        if words > best_words:
            best, best_words = angle, words
            if words >= UPRIGHT_WORDS:
                break
    if best_words < UPRIGHT_WORDS and time_left() <= 0:
        raise TurnUnknown(image.name)
    return best


def page_jpeg(image: Path, turn: int) -> bytes:
    """The page as the model reads it best: upright, grayscale, long side ≤ LONG_SIDE, JPEG quality 85."""
    from PIL import Image

    with Image.open(image, formats=PICTURE_FORMATS) as picture:
        page = picture.convert("L")
        if turn:
            page = page.rotate(turn, expand=True, fillcolor=255)
        page.thumbnail((LONG_SIDE, LONG_SIDE))
        buffer = BytesIO()
        page.save(buffer, "JPEG", quality=JPEG_QUALITY)
    return buffer.getvalue()


def page_pictures(content: bytes, kind: str | None = PDF) -> list[bytes]:
    """Every page as an upright grayscale JPEG; [] — no pdftoppm on this server, or not a PDF / picture."""
    with tempfile.TemporaryDirectory(prefix="erp-doc-") as temporary:
        try:
            images = page_images(content, kind, Path(temporary))
        except OcrUnavailable:
            return []
        return [page_jpeg(image, page_turn(image)) for image in images]
