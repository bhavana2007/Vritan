"""Local synthetic documents and account credentials. No external providers."""

import base64
import ctypes
from ctypes import wintypes
from hashlib import sha256
from html import escape
import json
import os
from pathlib import Path
import secrets
from tempfile import NamedTemporaryFile

import pymupdf


LABEL = "SYNTHETIC DEMO DOCUMENT"
TEMPLATES = (
    ("printed-prescription", "Printed prescription", "English", "Fictional outpatient consultation", "prescription"),
    ("handwritten-prescription", "Handwritten prescription", "English", "Fictional clinician's handwritten notes", "prescription"),
    ("blood-test", "Blood test report", "English", "Haemoglobin 13.4 g/dL | Platelets 241 x 10³/µL", "lab_report"),
    ("radiology-hi", "Radiology report", "Hindi", "काल्पनिक रेडियोलॉजी रिपोर्ट", "radiology"),
    ("discharge-te", "Discharge summary", "Telugu", "ఊహాత్మక వైద్య నివేదిక", "discharge_summary"),
    ("scanned-report", "Scanned diagnostic report", "English", "Synthetic follow-up specimen | Result 5.4%", "lab_report"),
    ("diagnostic-ta", "Diagnostic report", "Tamil", "கற்பனை மருத்துவ அறிக்கை", "lab_report"),
)


def _regular_directory(directory: Path):
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    if directory.resolve() != directory or not directory.is_dir():
        raise ValueError("The synthetic output directory must resolve to its explicit local path")


def _publish(path: Path, payload: bytes):
    # Publish only a complete file, with no replacement of an existing path.
    with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        stream.write(payload)
    try:
        if os.name == "nt":
            temporary.rename(path)  # Windows rename fails if the destination already exists.
        else:
            os.link(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def create_documents(directory: Path, dataset: str, indic_font: Path | None) -> dict[str, str]:
    _regular_directory(directory)
    windows_fonts = Path(os.getenv("WINDIR", "C:/Windows")) / "Fonts"
    indic_font = indic_font or windows_fonts / "Nirmala.ttc"
    if not indic_font.is_file():
        raise ValueError("Supply --indic-font with a font covering Hindi, Telugu and Tamil")
    archive = pymupdf.Archive(str(indic_font.parent))
    css = f"@font-face {{font-family: fixture; src: url('{indic_font.name}');}}"
    hashes = {}
    for key, title, language, body, _ in TEMPLATES:
        path = directory / f"synthetic-{dataset}-{key}.pdf"
        with pymupdf.open() as document:
            page = document.new_page(width=595, height=842)
            page.draw_rect(pymupdf.Rect(34, 34, 561, 808), color=(.76, .80, .84))
            page.draw_rect(pymupdf.Rect(35, 35, 560, 116), color=None, fill=(.10, .22, .31))
            page.insert_text((60, 74), LABEL, fontsize=19, color=(1, 1, 1))
            page.insert_text((60, 98), "VRITAN  /  Fictional clinical fixture", fontsize=11, color=(.84, .91, .96))
            page.insert_text((60, 161), title, fontsize=24)
            page.insert_text((60, 193), f"Language: {language}   |   Fixture: {key}", fontsize=11)
            page.draw_line((60, 213), (535, 213), color=(.76, .80, .84))
            if key == "handwritten-prescription" and (windows_fonts / "segoepr.ttf").is_file():
                page.insert_text((65, 268), body, fontname="fixturehand", fontfile=str(windows_fonts / "segoepr.ttf"), fontsize=18)
            else:
                page.insert_htmlbox(
                    (60, 246, 535, 370), f'<p style="font-family:fixture;font-size:16pt">{escape(body)}</p>',
                    css=css, archive=archive,
                )
            page.insert_text((60, 776), "For software testing only. Do not use for clinical decisions.", fontsize=11)
            if key == "scanned-report":
                with pymupdf.open() as raster:
                    raster.new_page(width=595, height=842).insert_image(page.rect, pixmap=page.get_pixmap(dpi=130))
                    payload = raster.tobytes(deflate=True, no_new_id=True)
            else:
                payload = document.tobytes(deflate=True, no_new_id=True)
        if path.exists():
            if path.resolve(strict=True) != path or path.read_bytes() != payload:
                raise ValueError("A synthetic document path already exists with different contents")
        else:
            _publish(path, payload)
        hashes[key] = sha256(payload).hexdigest()
    return hashes


class _Blob(ctypes.Structure):
    _fields_ = [("length", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_char))]


def _dpapi(payload: bytes, encrypt: bool) -> bytes:
    buffer = ctypes.create_string_buffer(payload)
    source = _Blob(len(payload), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char)))
    result = _Blob()
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    operation = crypt32.CryptProtectData if encrypt else crypt32.CryptUnprotectData
    if not operation(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(result)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(result.data, result.length)
    finally:
        free = ctypes.WinDLL("kernel32").LocalFree
        free.argtypes = [ctypes.c_void_p]
        free.restype = ctypes.c_void_p
        free(result.data)


def credentials(path: Path, accounts: dict[str, str]) -> dict[str, str]:
    _regular_directory(path.parent)
    if os.name != "nt" and path.parent.stat().st_mode & 0o077:
        raise ValueError("Restrict the private credentials directory to its owner")
    if path.exists():
        if path.resolve(strict=True) != path or not path.is_file():
            raise ValueError("The credential manifest path is unsafe")
        if os.name != "nt" and path.stat().st_mode & 0o077:
            raise ValueError("Restrict the credential manifest to its owner")
        data = path.read_bytes()
        payload = _dpapi(base64.b64decode(data, validate=True), False) if os.name == "nt" else data
        result = json.loads(payload)
        if set(result) != set(accounts) or any(result[key]["email"] != email for key, email in accounts.items()):
            raise ValueError("An incompatible credential manifest already exists")
    else:
        result = {key: {"email": email, "password": secrets.token_urlsafe(24)} for key, email in accounts.items()}
        payload = json.dumps(result, indent=2).encode()
        _publish(path, base64.b64encode(_dpapi(payload, True)) if os.name == "nt" else payload)
    return {key: value["password"] for key, value in result.items()}
