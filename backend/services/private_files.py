import base64
import io
import logging
import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from urllib.parse import quote
from uuid import uuid4

from fastapi import HTTPException
from fastapi.responses import FileResponse, StreamingResponse

import requests

from settings import hosted, storage_provider, upload_workspace

UPLOAD_ROOT = upload_workspace()
MAX_DOCUMENT_BYTES = 10 * 1024 * 1024
STORAGE_DIRECTORIES = {"verification_documents", "profile_pictures", "signatures", "branch-document-v1", "hospital_documents"}
logger = logging.getLogger(__name__)
PRIVATE_HEADERS = {
    "Cache-Control": "private, no-store",
    "Pragma": "no-cache",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": "sandbox; default-src 'none'",
}
IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg"}
DOCUMENT_TYPES = {**IMAGE_TYPES, ".pdf": "application/pdf", ".webp": "image/webp"}
SIGNATURES = {".pdf": b"%PDF-", ".png": b"\x89PNG\r\n\x1a\n", ".jpg": b"\xff\xd8\xff", ".jpeg": b"\xff\xd8\xff"}
FORMAT_LABELS = {
    ".jpg": ("JPEG image", ".jpg"),
    ".jpeg": ("JPEG image", ".jpeg"),
    ".png": ("PNG image", ".png"),
    ".webp": ("WebP image", ".webp"),
    ".pdf": ("PDF document", ".pdf"),
}
MIME_ALIASES = {
    "image/jpg": "image/jpeg",
    "image/pjpeg": "image/jpeg",
    "image/x-jpeg": "image/jpeg",
    "image/x-png": "image/png",
    "image/apng": "image/png",
    "application/x-pdf": "application/pdf",
    "binary/octet-stream": "application/octet-stream",
}


def detect_file_format(prefix: bytes) -> tuple[str | None, str | None]:
    """Identify a file's actual container from its leading magic bytes."""
    if not prefix:
        return None, None
    if prefix.startswith(b"\xff\xd8\xff"):
        return ".jpg", "JPEG image"
    if prefix.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png", "PNG image"
    if len(prefix) >= 12 and prefix[:4] == b"RIFF" and prefix[8:12] == b"WEBP":
        return ".webp", "WebP image"
    if prefix.startswith(b"%PDF-"):
        return ".pdf", "PDF document"
    if prefix.startswith((b"GIF87a", b"GIF89a")):
        return None, "GIF image"
    if prefix.startswith(b"BM"):
        return None, "BMP image"
    if prefix.startswith((b"II*\x00", b"MM\x00*")):
        return None, "TIFF image"
    if len(prefix) >= 12 and prefix[4:8] == b"ftyp":
        brand = prefix[8:12]
        if brand in {b"heic", b"heix", b"hevc", b"mif1", b"msf1"}:
            return None, "HEIC/HEIF image"
        if brand == b"avif":
            return None, "AVIF image"
    if prefix.startswith((b"MZ", b"\x7fELF", b"\xca\xfe\xba\xbe", b"\xcf\xfa\xed\xfe")):
        return None, "executable binary"
    if prefix.startswith(b"PK\x03\x04"):
        return None, "ZIP/Office archive"
    stripped = prefix.lstrip()
    if stripped.lower().startswith((b"<!doctype", b"<html", b"<svg", b"<?xml")):
        return None, "HTML/XML/SVG document"
    return None, None


def validate_document_signature(file, extension: str, filename: str | None = None):
    """Check the claimed file extension against actual magic bytes before storing or processing."""
    ext = (extension or "").lower()
    prefix = file.read(32)
    file.seek(0)

    if not prefix:
        raise HTTPException(
            status_code=422,
            detail="Corrupted or empty file: the uploaded file is empty (0 bytes). Please choose a valid JPG, PNG, WebP, or PDF file.",
        )

    if ext not in DOCUMENT_TYPES:
        raise HTTPException(
            status_code=415,
            detail=f"Unsupported file format '{ext or 'unknown'}'. Please upload a JPG, JPEG, PNG, WebP, or PDF file.",
        )

    actual_ext, actual_label = detect_file_format(prefix)
    if ext == ".webp":
        valid = actual_ext == ".webp"
    elif ext in {".jpg", ".jpeg"}:
        valid = actual_ext == ".jpg"
    else:
        valid = actual_ext == ext

    if valid:
        return

    display_name = safe_filename(filename) if filename else f"this {ext} file"
    expected_label, _ = FORMAT_LABELS[ext]
    if actual_ext in FORMAT_LABELS:
        suggested_label, suggested_ext = FORMAT_LABELS[actual_ext]
        raise HTTPException(
            status_code=415,
            detail=(
                f"File extension mismatch: '{display_name}' has a {ext} extension, "
                f"but its contents are actually a {suggested_label}. "
                f"Rename it to {suggested_ext} or export it as a {expected_label} and try again."
            ),
        )
    if actual_label:
        raise HTTPException(
            status_code=415,
            detail=(
                f"Unsupported file format: '{display_name}' appears to be a {actual_label}, "
                f"not a valid {expected_label}. Please upload a real JPG, PNG, WebP, or PDF file."
            ),
        )
    raise HTTPException(
        status_code=415,
        detail=(
            f"Unsupported or unrecognized file format for '{display_name}'. "
            f"Please upload a valid JPG, JPEG, PNG, WebP, or PDF file."
        ),
    )


def validate_medical_upload(path: Path, content_type: str | None):
    """Reject corrupt, mislabeled, or oversized records before processing or file-only storage."""
    import struct
    from PIL import Image

    extension = path.suffix.lower()
    mime = (content_type or "").partition(";")[0].strip().lower()
    mime = MIME_ALIASES.get(mime, mime)
    if mime not in {"", "application/octet-stream", DOCUMENT_TYPES[extension]}:
        expected_mime = DOCUMENT_TYPES[extension]
        raise HTTPException(
            status_code=415,
            detail=(
                f"File extension mismatch: the browser reported format '{mime}', "
                f"which does not match '{extension}' ({expected_mime}). Export the file again in its actual format."
            ),
        )
    if extension == ".pdf":
        import fitz

        try:
            with fitz.open(path) as document:
                valid = document.is_pdf and not document.needs_pass and not document.is_repaired and document.page_count > 0
        except (ValueError, RuntimeError, OSError):
            valid = False
        if not valid:
            raise HTTPException(
                status_code=422,
                detail="Corrupted or locked PDF: this PDF is damaged or password-protected. Export a readable PDF and retry.",
            )
        return

    try:
        with Image.open(path) as image:
            if image.width * image.height > 40_000_000:
                raise HTTPException(
                    status_code=413,
                    detail="File size exceeded: the image exceeds 40 megapixels. Resize it before uploading.",
                )
            image.verify()
        with Image.open(path) as image:
            image.load()
    except HTTPException:
        raise
    except (OSError, ValueError, SyntaxError, EOFError, RuntimeError, struct.error, Image.DecompressionBombError):
        raise HTTPException(
            status_code=422,
            detail="Corrupted image file: this image is incomplete or damaged. Export or capture it again and retry.",
        ) from None


def safe_filename(filename: str | None) -> str:
    leaf = (filename or "document").replace("\\", "/").split("/")[-1]
    leaf = "".join(char for char in leaf if char.isprintable() and char not in ':?*<>|"').strip(" .")
    return leaf[:240] or "document"


def _object_key(reference: str | None, directory: str | None) -> str:
    relative = (reference or "").removeprefix("/uploads/").removeprefix("uploads/")
    if directory and relative.startswith(f"{directory}/"):
        relative = relative[len(directory) + 1:]
    if (directory and directory not in STORAGE_DIRECTORIES) or relative in {"", ".", ".."} or relative.endswith((".", " ")) or any(
        char in relative for char in ("/", "\\", ":", "\x00", "?", "#")
    ):
        raise HTTPException(status_code=404, detail="Uploaded file is not available")
    return f"{directory}/{relative}" if directory else relative


@lru_cache(maxsize=1)
def _s3():
    import boto3
    from botocore.config import Config

    return boto3.client(
        "s3", endpoint_url=os.environ["S3_ENDPOINT_URL"], region_name=os.getenv("S3_REGION", "auto"),
        aws_access_key_id=os.environ["S3_ACCESS_KEY_ID"], aws_secret_access_key=os.environ["S3_SECRET_ACCESS_KEY"],
        config=Config(signature_version="s3v4", connect_timeout=3, read_timeout=8,
                      retries={"total_max_attempts": 2, "mode": "standard"},
                      request_checksum_calculation="when_required", response_checksum_validation="when_required",
                      s3={"addressing_style": os.getenv("S3_ADDRESSING_STYLE", "path")}),
    )


class _SupabaseStreamingBody:
    """Adapter matching boto3 StreamingBody methods over a streamed HTTP response."""

    def __init__(self, response: requests.Response):
        self._response = response

    def iter_chunks(self, chunk_size: int = 64 * 1024):
        yield from self._response.iter_content(chunk_size=chunk_size)

    def read(self, amt: int | None = None) -> bytes:
        data = self._response.content
        return data[:amt] if amt is not None else data

    def close(self):
        self._response.close()


def _supabase_headers() -> dict[str, str]:
    key = os.environ["SUPABASE_SERVICE_ROLE_KEY"].strip()
    return {"apikey": key, "Authorization": f"Bearer {key}"}


def _supabase_base() -> tuple[str, str]:
    url = os.environ["SUPABASE_URL"].strip().rstrip("/")
    bucket = os.environ["SUPABASE_STORAGE_BUCKET"].strip()
    return f"{url}/storage/v1", bucket


def _supabase_is_missing(resp: requests.Response) -> bool:
    if resp.status_code == 404:
        return True
    if resp.status_code == 400:
        try:
            body = resp.json()
            code = str(body.get("statusCode") or body.get("error") or "").lower()
            msg = str(body.get("message") or "").lower()
            return "404" in code or "not_found" in code or "not found" in msg
        except ValueError:
            return False
    return False


def _supabase_request(operation: str, **kwargs):
    try:
        base, bucket = _supabase_base()
        headers = _supabase_headers()
    except KeyError:
        raise HTTPException(status_code=503, detail="Private storage is unavailable") from None

    try:
        if operation == "head_bucket":
            resp = requests.get(
                f"{base}/bucket/{quote(bucket, safe='')}",
                headers=headers, allow_redirects=False, timeout=(3, 8),
            )
            if not resp.ok:
                raise HTTPException(status_code=503, detail="Private storage is unavailable")
            if resp.json().get("public") is not False:
                raise HTTPException(status_code=503, detail="Private storage bucket must be private")
            return {}

        key = quote(kwargs["Key"], safe="/")
        if operation == "head_object":
            resp = requests.head(
                f"{base}/object/{quote(bucket, safe='')}/{key}",
                headers=headers, allow_redirects=False, timeout=(3, 8),
            )
            if _supabase_is_missing(resp):
                raise HTTPException(status_code=404, detail="Uploaded file is not available")
            if not resp.ok:
                raise HTTPException(status_code=503, detail="Private storage is unavailable")
            length = int(resp.headers.get("Content-Length") or "0")
            if length <= 0:
                probe = requests.get(
                    f"{base}/object/{quote(bucket, safe='')}/{key}",
                    headers={**headers, "Range": "bytes=0-0"}, allow_redirects=False, timeout=(3, 8),
                )
                if _supabase_is_missing(probe):
                    raise HTTPException(status_code=404, detail="Uploaded file is not available")
                if not probe.ok:
                    raise HTTPException(status_code=503, detail="Private storage is unavailable")
                cr = probe.headers.get("Content-Range", "")
                if "/" in cr and cr.rsplit("/", 1)[-1].isdigit():
                    length = int(cr.rsplit("/", 1)[-1])
                else:
                    length = int(probe.headers.get("Content-Length") or len(probe.content))
            return {"ContentLength": length}

        if operation == "get_object":
            req_headers = {**headers}
            if kwargs.get("Range"):
                req_headers["Range"] = kwargs["Range"]
            resp = requests.get(
                f"{base}/object/{quote(bucket, safe='')}/{key}",
                headers=req_headers, stream=True, allow_redirects=False, timeout=(3, 15),
            )
            if _supabase_is_missing(resp):
                resp.close()
                raise HTTPException(status_code=404, detail="Uploaded file is not available")
            if not resp.ok:
                resp.close()
                raise HTTPException(status_code=503, detail="Private storage is unavailable")
            return {"Body": _SupabaseStreamingBody(resp)}

        if operation == "put_object":
            put_headers = {
                **headers,
                "Content-Type": kwargs["ContentType"],
                "Content-Length": str(kwargs["ContentLength"]),
                "x-upsert": "false",
            }
            resp = requests.post(
                f"{base}/object/{quote(bucket, safe='')}/{key}",
                headers=put_headers, data=kwargs["Body"], allow_redirects=False, timeout=(3, 20),
            )
            if not resp.ok:
                raise HTTPException(status_code=503, detail="Private storage is unavailable")
            return {}

        if operation == "delete_object":
            resp = requests.delete(
                f"{base}/object/{quote(bucket, safe='')}",
                headers={**headers, "Content-Type": "application/json"},
                json={"prefixes": [kwargs["Key"]]}, allow_redirects=False, timeout=(3, 8),
            )
            if _supabase_is_missing(resp):
                return {}
            if not resp.ok:
                raise HTTPException(status_code=503, detail="Private storage is unavailable")
            return {}
    except HTTPException:
        raise
    except (requests.RequestException, ValueError):
        raise HTTPException(status_code=503, detail="Private storage is unavailable") from None
    raise HTTPException(status_code=503, detail="Private storage is unavailable")


def _request(operation, **kwargs):
    if storage_provider() == "supabase":
        return _supabase_request(operation, **kwargs)

    from botocore.exceptions import BotoCoreError, ClientError

    try:
        return getattr(_s3(), operation)(Bucket=os.environ["S3_BUCKET"], **kwargs)
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") in {"404", "NoSuchKey", "NotFound"}:
            raise HTTPException(status_code=404, detail="Uploaded file is not available") from None
        raise HTTPException(status_code=503, detail="Private storage is unavailable") from None
    except (BotoCoreError, KeyError):
        raise HTTPException(status_code=503, detail="Private storage is unavailable") from None


def check_storage():
    try:
        _request("head_bucket")
    except HTTPException:
        raise HTTPException(status_code=503, detail="Private storage is unavailable") from None


@dataclass(frozen=True)
class RemoteFile:
    key: str
    size: int

    @property
    def suffix(self):
        return Path(self.key).suffix

    @property
    def name(self):
        return self.key.rsplit("/", 1)[-1]

    def chunks(self):
        body = _request("get_object", Key=self.key)["Body"]
        try:
            yield from body.iter_chunks(chunk_size=64 * 1024)
        finally:
            body.close()

    def read_bytes(self):
        return b"".join(self.chunks())

    def prefix(self):
        body = _request("get_object", Key=self.key, Range="bytes=0-11")["Body"]
        try:
            return io.BytesIO(body.read(12))
        finally:
            body.close()


def resolve_upload(reference: str | None, directory: str | None = None) -> Path | RemoteFile:
    """Resolve an existing object after the caller authorizes its database record."""
    key = _object_key(reference, directory)
    if hosted():
        size = _request("head_object", Key=key)["ContentLength"]
        if not 0 < size <= MAX_DOCUMENT_BYTES:
            raise HTTPException(status_code=404, detail="Uploaded file is not available")
        return RemoteFile(key, size)
    root = UPLOAD_ROOT.resolve()
    candidate = root / key
    try:
        if candidate.resolve(strict=True) == candidate and candidate.is_file():
            return candidate
    except (OSError, RuntimeError):
        pass
    raise HTTPException(status_code=404, detail="Uploaded file is not available")


def private_file(path: Path | RemoteFile, filename: str | None = None, *, attachment: bool = False):
    media_type = DOCUMENT_TYPES.get(path.suffix.lower())
    display_name = safe_filename(filename or path.name)
    disposition = "inline" if media_type and not attachment else "attachment"
    if isinstance(path, RemoteFile):
        return StreamingResponse(path.chunks(), media_type=media_type or "application/octet-stream", headers={
            **PRIVATE_HEADERS, "Content-Length": str(path.size),
            "Content-Disposition": f"{disposition}; filename*=UTF-8''{quote(display_name, safe='')}",
        })
    return FileResponse(
        path, filename=display_name, headers=PRIVATE_HEADERS,
        media_type=media_type or "application/octet-stream",
        content_disposition_type=disposition,
    )


def store_upload(file, extension: str, directory: str | None = None, *, limit: int = MAX_DOCUMENT_BYTES,
                 filename: str | None = None) -> str:
    validate_document_signature(file, extension)
    file.seek(0, 2)
    size = file.tell()
    file.seek(0)
    if size > limit:
        raise HTTPException(status_code=413, detail="The file exceeds the upload limit")
    key = _object_key(filename or f"{uuid4().hex}{extension}", directory)
    if hosted():
        _request("put_object", Key=key, Body=file, ContentLength=size, ContentType=DOCUMENT_TYPES[extension])
    else:
        import shutil

        path = UPLOAD_ROOT.resolve() / key
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.parent.resolve() != path.parent:
            raise HTTPException(status_code=503, detail="Private storage is unavailable")
        created = False
        try:
            with path.open("xb") as output:
                created = True
                shutil.copyfileobj(file, output, length=64 * 1024)
        except OSError:
            if created:
                path.unlink(missing_ok=True)
            raise HTTPException(status_code=503, detail="Private storage is unavailable") from None
    return f"/uploads/{key}"


def discard_upload(reference: str, directory: str | None = None):
    """Best effort cleanup for an object no database record refers to."""
    try:
        if hosted():
            _request("delete_object", Key=_object_key(reference, directory))
        else:
            resolve_upload(reference, directory).unlink()
    except (HTTPException, OSError):
        logger.warning("Private object cleanup could not confirm deletion")


def persist_processed(path: Path, *, filename: str | None = None) -> str:
    if hosted():
        with path.open("rb") as stream:
            return store_upload(stream, path.suffix.lower(), filename=filename)
    if filename:
        replacement = path.with_name(filename)
        path.replace(replacement)
        return f"/uploads/{replacement.name}"
    return f"/uploads/{path.name}"


def validate_stored_signature(path: Path | RemoteFile):
    with (path.prefix() if isinstance(path, RemoteFile) else path.open("rb")) as stream:
        validate_document_signature(stream, path.suffix.lower())


def signature_data_uri(reference: str | None) -> str | None:
    if not reference:
        return None
    try:
        path = resolve_upload(reference, "signatures")
        media_type = IMAGE_TYPES.get(path.suffix.lower())
        size = path.size if isinstance(path, RemoteFile) else path.stat().st_size
        if media_type and size <= 5 * 1024 * 1024:
            return f"data:{media_type};base64,{base64.b64encode(path.read_bytes()).decode('ascii')}"
    except (HTTPException, OSError):
        pass
    return None
