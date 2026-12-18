from settings import local_debug
from contextlib import nullcontext
import gc
import os
import re
import shutil
from tempfile import TemporaryDirectory
import threading
import time
from pathlib import Path
from typing import Literal

import requests
import cv2
import numpy as np
from pdf2image import convert_from_path
from PIL import Image, ImageOps
from services.provider_budget import (
    document_provider_enabled,
    provider_block_reason,
    record_integration_event,
    take_provider_request,
)
from settings import hosted
from services.private_files import DOCUMENT_TYPES


OCR_API_URL = "https://api.ocr.space/parse/image"
OCR_API_KEY = os.getenv("OCR_SPACE_API_KEY")
MAX_OCR_PAGES = 3
_HOSTED_HEAVY_OCR_SEMAPHORE = threading.Semaphore(1)


def _hosted_heavy_ocr_guard():
    return _HOSTED_HEAVY_OCR_SEMAPHORE if hosted() else nullcontext()

OCRErrorType = Literal[
    "providers_disabled",
    "unapproved_document",
    "quota_exceeded",
    "api_error",
    "timeout",
    "network",
    "payload_too_large",
    "processing_error",
]


def _ocr_api_key() -> str:
    return OCR_API_KEY or os.getenv("OCR_SPACE_API_KEY") or ""


def _diagnose_ocr_unavailable() -> tuple[str, OCRErrorType]:
    if not _ocr_api_key():
        return ("OCR API credentials are not configured.", "providers_disabled")
    block_reason = provider_block_reason("ocr", document=True)
    if block_reason == "providers_disabled":
        return ("External OCR providers are disabled in this environment.", "providers_disabled")
    if block_reason == "unapproved_document":
        return (
            "External OCR is restricted to approved synthetic documents in this environment.",
            "unapproved_document",
        )
    return ("OCR service daily quota exceeded or temporarily unavailable.", "quota_exceeded")


class OCRError(Exception):
    """Base exception for OCR failures."""
    def __init__(self, message: str, error_type: OCRErrorType):
        self.message = message
        self.error_type = error_type


class OCRTranscript(str):
    """Keep page provenance with the text while preserving existing string callers."""

    def __new__(cls, text, page_methods, unread_pages, total_pages):
        transcript = super().__new__(cls, text)
        transcript.page_methods = page_methods
        transcript.unread_pages = unread_pages
        transcript.total_pages = total_pages
        return transcript


def clean_ocr_text(text: str | None) -> str:
    """Normalize common OCR spacing and line-break artifacts."""
    if not text:
        return ""

    cleaned = str(text).replace("\r", "\n")
    cleaned = re.sub(r"[|]{2,}", " ", cleaned)
    cleaned = re.sub(r"[_~`]+", " ", cleaned)
    cleaned = re.sub(r"[ \t]+", " ", cleaned)
    cleaned = re.sub(r" *\n *", "\n", cleaned)
    cleaned = re.sub(r"(?m)^\s*[-:.,]{1,3}\s*$", "", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    cleaned = re.sub(r"([A-Za-z])-\n([A-Za-z])", r"\1\2", cleaned)
    return cleaned.strip()


def deskew_image(image):
    """Deskew / tilt correction using OpenCV."""
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) if image.ndim == 3 else image
    _, mask = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU)
    coords = cv2.findNonZero(mask)
    if coords is None or len(coords) < 25:
        return image
    angle = cv2.minAreaRect(coords)[-1]

    angle = (angle + 45) % 90 - 45

    if abs(angle) < 0.5 or abs(angle) > 25:
        return image

    (h, w) = image.shape[:2]
    center = (w // 2, h // 2)
    M = cv2.getRotationMatrix2D(center, angle, 1.0)
    return cv2.warpAffine(image, M, (w, h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)


def _correct_perspective(gray):
    height, width = gray.shape
    outlines, _ = cv2.findContours(cv2.Canny(gray, 55, 155), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not outlines:
        return gray
    largest = max(outlines, key=cv2.contourArea)
    corners = cv2.approxPolyDP(largest, 0.02 * cv2.arcLength(largest, True), True)
    if len(corners) != 4 or not cv2.isContourConvex(corners) or cv2.contourArea(corners) < 0.55 * height * width:
        return gray
    points = corners.reshape(4, 2).astype(np.float32)
    sums, diffs = points.sum(axis=1), np.diff(points, axis=1).ravel()
    ordered = points[[sums.argmin(), diffs.argmin(), sums.argmax(), diffs.argmax()]]
    if len(set(map(tuple, ordered))) != 4:
        return gray
    tl, tr, br, bl = ordered
    target_w = int(max(np.linalg.norm(tr - tl), np.linalg.norm(br - bl)))
    target_h = int(max(np.linalg.norm(bl - tl), np.linalg.norm(br - tr)))
    if min(target_h, target_w) < 240:
        return gray
    target = np.float32([[0, 0], [target_w - 1, 0], [target_w - 1, target_h - 1], [0, target_h - 1]])
    return cv2.warpPerspective(gray, cv2.getPerspectiveTransform(ordered, target), (target_w, target_h))


def measure_document_image(path: Path) -> float | None:
    """Score source resolution, contrast and edge clarity before enhancement."""
    try:
        if path.suffix.lower() == ".pdf":
            import pymupdf
            with pymupdf.open(path) as pdf:
                pixmap = pdf[0].get_pixmap(dpi=100, colorspace=pymupdf.csGRAY, alpha=False)
                gray = np.frombuffer(pixmap.samples, dtype=np.uint8).reshape(pixmap.height, pixmap.width)
        else:
            with Image.open(path) as source:
                if source.width * source.height > 16_000_000:
                    return None
                image = ImageOps.exif_transpose(source).convert("L")
                image.thumbnail((1600, 1600))
                gray = np.asarray(image)
        contrast = min(1.0, float(gray.std()) / 32)
        clarity = min(1.0, float(cv2.Laplacian(gray, cv2.CV_64F).var()) / 200)
        resolution = min(1.0, min(gray.shape) / 750)
        return round(100 * (0.4 * clarity + 0.35 * contrast + 0.25 * resolution), 1)
    except (OSError, ValueError, TypeError, IndexError, RuntimeError, cv2.error):
        return None


def _normalize_pil_for_ocr(img: Image.Image) -> tuple[Image.Image, bool]:
    """Return an EXIF-corrected RGB/L copy and whether conversion/transposition changed the image."""
    changed = False
    oriented = ImageOps.exif_transpose(img)
    if oriented is not img:
        changed = True
    img = oriented

    if img.mode in ("RGBA", "LA", "PA") or (img.mode == "P" and "transparency" in img.info):
        rgba = img.convert("RGBA")
        rgb = Image.new("RGB", rgba.size, "white")
        rgb.paste(rgba, mask=rgba.getchannel("A"))
        return rgb, True
    if img.mode not in ("RGB", "L"):
        return img.convert("RGB"), True
    return img.copy(), changed


def _estimate_image_score(gray: np.ndarray) -> float:
    """Fast local clarity & contrast score for choosing whether enhancement helped."""
    if gray is None or gray.size == 0:
        return 0.0
    contrast = min(1.0, float(gray.std()) / 42.0)
    clarity = min(1.0, float(cv2.Laplacian(gray, cv2.CV_64F).var()) / 220.0)
    return 0.55 * clarity + 0.45 * contrast


def _ocr_text_readability(text: str) -> float:
    """Heuristic score of extracted OCR text readability (favors real words over symbol noise)."""
    stripped = (text or "").strip()
    if not stripped:
        return 0.0
    alpha = sum(1 for ch in stripped if ch.isalpha())
    digits = sum(1 for ch in stripped if ch.isdigit())
    non_space = sum(1 for ch in stripped if not ch.isspace())
    if non_space == 0:
        return 0.0
    alnum_ratio = (alpha + digits) / non_space
    words = [w for w in re.split(r"\s+", stripped) if sum(1 for c in w if c.isalpha()) >= 2]
    return alpha * alnum_ratio + len(words) * 4.0


def preprocess_image_cv2(file_path: Path) -> Path:
    """OpenCV preprocessing on a working copy: EXIF orientation, perspective, deskew, contrast & denoising."""
    if file_path.suffix.lower() not in {".jpg", ".jpeg", ".png", ".webp"}:
        return file_path

    try:
        with _hosted_heavy_ocr_guard():
            with Image.open(file_path) as source:
                if hosted() and source.width * source.height > 4_000_000:
                    return file_path
                normalized, _ = _normalize_pil_for_ocr(source)
            max_dim = 1600 if hosted() else 2200
            normalized.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
            if normalized.mode == "L":
                bgr = cv2.cvtColor(np.asarray(normalized), cv2.COLOR_GRAY2BGR)
            else:
                bgr = cv2.cvtColor(np.asarray(normalized), cv2.COLOR_RGB2BGR)
            normalized.close()

            gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
            del bgr
            baseline_score = _estimate_image_score(gray)

            # Perspective & deskew on working copy
            warped = _correct_perspective(gray)
            del gray
            deskewed = deskew_image(warped)
            del warped

            # Gentle background illumination normalization + CLAHE where contrast/lighting is uneven or dim
            candidate = deskewed
            if candidate.std() < 44 or candidate.mean() < 155 or candidate.mean() > 235:
                candidate = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(candidate)

            # Light edge-preserving denoising only when beneficial
            smoothed = cv2.bilateralFilter(candidate, d=5, sigmaColor=35, sigmaSpace=35)
            noise = cv2.absdiff(candidate, smoothed)
            if np.mean(noise > 18) > 0.18:
                candidate = smoothed
            del smoothed, noise

            enhanced_score = _estimate_image_score(candidate)
            final_img = candidate if enhanced_score >= baseline_score * 0.90 else deskewed

            out_ext = ".jpg" if file_path.suffix.lower() == ".webp" else file_path.suffix.lower()
            preprocessed_path = file_path.parent / f"{file_path.stem}_cv2{out_ext}"
            cv2.imwrite(str(preprocessed_path), final_img)
            del final_img, candidate, deskewed
            if hosted():
                gc.collect()
            if preprocessed_path.exists():
                local_debug("[PREPROCESS] OpenCV enhancement completed")
                return preprocessed_path
            return file_path
    except Exception as e:
        local_debug(f"[PREPROCESS] OpenCV error: {e}")
        return file_path


def compress_image(file_path: Path) -> Path:
    """Create a separate OCR-ready JPEG working copy when size, format, mode, or orientation requires it."""
    suffix = file_path.suffix.lower()
    if suffix not in {".jpg", ".jpeg", ".png", ".webp"}:
        return file_path

    try:
        file_bytes = file_path.stat().st_size
        with Image.open(file_path) as raw_img:
            img, mode_changed = _normalize_pil_for_ocr(raw_img)
            original_width, original_height = img.size
            needs_copy = mode_changed or suffix == ".webp" or file_bytes > 900_000

            if max(original_width, original_height) > 1500:
                needs_copy = True
                img.thumbnail((1500, 1500), Image.Resampling.LANCZOS)

            if not needs_copy:
                return file_path

            compressed_path = file_path.parent / f"{file_path.stem}_comp.jpg"
            save_img = img if img.mode in ("RGB", "L") else img.convert("RGB")
            for max_dim, quality in ((None, 85), (None, 72), (1200, 68), (1000, 60)):
                candidate = save_img.copy()
                if max_dim and max(candidate.size) > max_dim:
                    candidate.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
                candidate.save(compressed_path, "JPEG", quality=quality, optimize=True)
                if compressed_path.stat().st_size <= 950_000:
                    break
            return compressed_path
    except Exception as e:
        local_debug(f"[COMPRESSION] ERROR: {e}")
        return file_path


def _call_ocr_api(path: Path, *, engine: int = 2) -> str:
    """Internal function to call OCR.Space API for a single image."""
    if hosted() and path.stat().st_size > 1_000_000:
        raise OCRError("This file exceeds the configured OCR limit", "payload_too_large")
    api_key = _ocr_api_key()
    if not api_key or not take_provider_request("ocr", document=True):
        message, reason = _diagnose_ocr_unavailable()
        raise OCRError(message, reason)
    try:
        with path.open("rb") as file_handle:
            response = requests.post(
                OCR_API_URL,
                files={"file": (path.name, file_handle, DOCUMENT_TYPES[path.suffix.lower()])},
                data={
                    "apikey": api_key,
                    "language": os.getenv("OCR_SPACE_LANGUAGE") or ("auto" if engine != 1 else "eng"),
                    "OCREngine": engine,
                    "detectOrientation": "true",
                },
                timeout=(5, 25),
            )
        
        if response.status_code == 413:
            record_integration_event("ocr", "error", operation="parse_image", error="HTTP 413 payload_too_large")
            raise OCRError("Image too large. Please upload a smaller image.", "payload_too_large")
        if response.status_code in (401, 403):
            record_integration_event("ocr", "error", operation="parse_image", error=f"HTTP {response.status_code} unauthorized")
            raise OCRError("OCR provider rejected credentials or access.", "providers_disabled")
        if response.status_code == 429:
            record_integration_event("ocr", "quota_exceeded", operation="parse_image", error="HTTP 429 rate_limited")
            raise OCRError("OCR provider rate limit or daily quota reached.", "quota_exceeded")
        
        response.raise_for_status()
        result = response.json()
        
        if result.get("IsErroredOnProcessing"):
            error_message = result.get("ErrorMessage", "Unknown OCR processing error")
            msg_lower = str(error_message).lower()
            if "e101" in msg_lower or "timed out" in msg_lower or "timeout" in msg_lower:
                record_integration_event("ocr", "error", operation="parse_image", error="OCR timeout")
                raise OCRError(f"OCR processing timed out: {error_message}", "timeout")
            if "limit" in msg_lower or "quota" in msg_lower:
                record_integration_event("ocr", "quota_exceeded", operation="parse_image", error="OCR quota reached")
                raise OCRError(f"OCR provider quota reached: {error_message}", "quota_exceeded")
            record_integration_event("ocr", "error", operation="parse_image", error=str(error_message)[:200])
            raise OCRError(f"OCR processing failed: {error_message}", "processing_error")

        parsed_results = result.get("ParsedResults") or []
        record_integration_event("ocr", "success", operation="parse_image")
        if not parsed_results:
            return ""
            
        return "\n\n".join(item.get("ParsedText", "") for item in parsed_results if isinstance(item, dict))
        
    except requests.Timeout as e:
        raise OCRError("OCR service timed out. Please try again.", "timeout")
    except requests.ConnectionError as e:
        raise OCRError("Network error connecting to OCR service.", "network")
    except requests.HTTPError as e:
        if e.response.status_code >= 500:
            raise OCRError("OCR service temporarily unavailable.", "api_error")
        raise OCRError(f"OCR service error: {str(e)}", "api_error")
    except requests.RequestException as e:
        raise OCRError("Failed to process image with OCR service.", "network")
    except ValueError as e:
        raise OCRError("OCR service returned invalid response.", "api_error")


def extract_native_text_from_pdf(pdf_path: Path) -> str:
    try:
        import fitz  # PyMuPDF
        with fitz.open(pdf_path) as doc:
            pages = [(index + 1, doc[index].get_text()[:20000].strip()) for index in range(min(len(doc), MAX_OCR_PAGES))]
            return "\n\n".join((f"--- Page {page} ---\n{content}" if len(doc) > 1 else content)
                                 for page, content in pages if content)
    except Exception as e:
        local_debug(f"[OCR] PyMuPDF native text extraction failed: {e}")
        if hosted():
            return ""
        try:
            from pypdf import PdfReader
            reader = PdfReader(pdf_path)
            text = ""
            for page in reader.pages[:MAX_OCR_PAGES]:
                text += page.extract_text() or ""
            return text.strip()
        except Exception as e2:
            local_debug(f"[OCR] pypdf native text extraction failed: {e2}")
            return ""


def _render_pdf_pages_pymupdf(pdf_path: Path, output_dir: Path, max_pages: int = 3) -> list[Path]:
    """Render PDF pages to temporary JPEGs using PyMuPDF when Poppler is unavailable."""
    rendered: list[Path] = []
    try:
        import fitz  # PyMuPDF
        zoom = 150 / 72 if hosted() else 200 / 72
        matrix = fitz.Matrix(zoom, zoom)
        with _hosted_heavy_ocr_guard():
            with fitz.open(pdf_path) as doc:
                for i in range(min(len(doc), max_pages)):
                    pix = doc[i].get_pixmap(matrix=matrix, alpha=False)
                    page_path = output_dir / f"{pdf_path.stem}_fitz_page_{i}.jpg"
                    pix.save(str(page_path))
                    pix = None
                    rendered.append(page_path)
            if hosted():
                gc.collect()
    except Exception as e:
        local_debug(f"[OCR] PyMuPDF page rendering failed: {e}")
    return rendered


def extract_text_from_file(file_path: str | Path) -> str:
    start_time = time.time()
    path = Path(file_path)
    if not path.exists():
        raise OCRError("Uploaded file not found", "network")
        
    # Check if PDF contains selectable native text first
    if path.suffix.lower() == ".pdf":
        local_debug(f"[OCR] Checking if PDF has native/selectable text...")
        transcript = _read_mixed_pdf(path)
        if transcript is not None:
            return transcript

    if not _ocr_api_key() or not document_provider_enabled():
        message, reason = _diagnose_ocr_unavailable()
        raise OCRError(message, reason)

    with TemporaryDirectory(prefix="vritan-ocr-") as scratch:
        working_copy = Path(scratch) / ("document" + path.suffix)
        shutil.copyfile(path, working_copy)
        return _extract_with_ocr(working_copy, start_time)


def _read_mixed_pdf(path):
    """Prefer original text per page and OCR only scanned pages within the limit."""
    import pymupdf

    try:
        pdf = pymupdf.open(path)
    except (RuntimeError, ValueError, OSError):
        return None
    with pdf:
        pages = range(min(len(pdf), MAX_OCR_PAGES))
        page_texts = {i: pdf[i].get_text()[:20000].strip() for i in pages}
        scanned = {i for i in pages if len(page_texts[i]) < 30 and pdf[i].get_images()}
        if not any(len(value) > 30 for index, value in page_texts.items() if index not in scanned):
            return None
        methods = {index + 1: "native_pdf" for index, value in page_texts.items() if value and index not in scanned}
        unread = set()
        provider_ready = bool(_ocr_api_key() and document_provider_enabled())
        with TemporaryDirectory(prefix="vritan-mixed-pdf-") as scratch:
            for index in sorted(scanned):
                if not provider_ready:
                    unread.add(index + 1)
                    continue
                page_path = Path(scratch) / f"page-{index + 1}.jpg"
                try:
                    pdf[index].get_pixmap(dpi=150, alpha=False).save(str(page_path))
                    result = _call_ocr_api(compress_image(preprocess_image_cv2(page_path)))
                    if not result.strip():
                        unread.add(index + 1)
                        continue
                    page_texts[index] = result
                    methods[index + 1] = "ocr_space"
                except (OCRError, RuntimeError, ValueError, OSError):
                    unread.add(index + 1)
        combined = "\n\n".join(
            (f"--- Page {index + 1} ---\n" if len(pdf) > 1 else "") + page_texts[index]
            for index in pages if index + 1 in methods
        )
        return OCRTranscript(clean_ocr_text(combined), methods, sorted(unread), len(pdf))


def _extract_with_ocr(path: Path, start_time: float) -> str:

    parsed_text = ""

    # Split PDF into images locally
    if path.suffix.lower() == ".pdf":
        local_debug(f"[OCR] Processing PDF...")
        try:
            page_paths: list[Path] = []
            if shutil.which("pdftoppm") is not None and shutil.which("pdfinfo") is not None:
                pages = convert_from_path(str(path), dpi=150, last_page=MAX_OCR_PAGES, size=1500,
                                          timeout=10, thread_count=1)
                for i, page in enumerate(pages):
                    page_path = path.parent / f"{path.stem}_page_{i}.jpg"
                    page.save(page_path, "JPEG")
                    page_paths.append(page_path)
            else:
                local_debug("[OCR] Poppler dependency not found. Rendering scanned PDF via PyMuPDF.")
                page_paths = _render_pdf_pages_pymupdf(path, path.parent, max_pages=3)

            if page_paths:
                for i, page_path in enumerate(page_paths):
                    local_debug(f"[OCR] Processing page {i+1}/{len(page_paths)}")
                    processed = preprocess_image_cv2(page_path)
                    compressed = compress_image(processed)
                    page_text = _call_ocr_api(compressed)
                    if not page_text.strip():
                        raw_compressed = compress_image(page_path)
                        page_text = _call_ocr_api(raw_compressed, engine=1)
                    if page_text.strip():
                        parsed_text += f"\n\n--- Page {i+1} ---\n\n" + page_text
            else:
                parsed_text = _call_ocr_api(path)
                    
        except OCRError:
            raise
        except Exception as e:
            local_debug(f"[OCR] PDF splitting failed: {e}")
            try:
                local_debug("[OCR] Trying fallback: direct OCR on PDF...")
                parsed_text = _call_ocr_api(path)
            except OCRError:
                raise
            except Exception as e_fallback:
                local_debug(f"[OCR] Fallback OCR failed: {e_fallback}")
                raise OCRError("Unable to process this document.", "processing_error")
    else:
        # Standard image pipeline
        processed = preprocess_image_cv2(path)
        compressed = compress_image(processed)
        try:
            parsed_text = _call_ocr_api(compressed, engine=2)
        except OCRError as e:
            if e.error_type != "processing_error":
                raise
            parsed_text = ""
        if not parsed_text.strip() or _ocr_text_readability(parsed_text) < 28.0:
            # Fallback to un-thresholded color-preserving image with Engine 1 for faint/handwritten ink
            raw_compressed = compress_image(path)
            try:
                engine1_text = _call_ocr_api(raw_compressed, engine=1)
            except OCRError as e:
                if not parsed_text.strip() and e.error_type != "processing_error":
                    raise
                engine1_text = ""
            if _ocr_text_readability(engine1_text) > _ocr_text_readability(parsed_text):
                parsed_text = engine1_text

    if not parsed_text.strip():
        raise OCRError("OCR service could not extract readable text from this file.", "processing_error")

    cleaned = clean_ocr_text(parsed_text)
    elapsed_time = time.time() - start_time
    local_debug(f"[OCR] SUCCESS (took {elapsed_time:.2f}s, length: {len(cleaned)})")
    
    return cleaned
