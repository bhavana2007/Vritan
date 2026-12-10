"""Copy the reviewed staging source files into a new directory without Git history."""

import argparse
import hashlib
from pathlib import Path, PurePosixPath
import re
import stat

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "scripts" / "staging-source.txt"
SECRET_PATTERNS = {
    "private key": re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |ENCRYPTED )?PRIVATE KEY-----"),
    "provider token": re.compile(r"\b(?:AIza[0-9A-Za-z_-]{35}|gh[pousr]_[0-9A-Za-z]{30,}|AKIA[0-9A-Z]{16})\b"),
    "signed session": re.compile(r"\beyJ[A-Za-z0-9_-]{16,}\.eyJ[A-Za-z0-9_-]{12,}\.[A-Za-z0-9_-]{20,}\b"),
    "database URL with password": re.compile(r"(?:mysql|mariadb)(?:\+pymysql)?://[^/\s:@]+:[^/@\s]+@"),
    "embedded SMTP credential": re.compile(r'''(?im)^\s*(?:SMTP_PASSWORD|SMTP_PASS)\s*=\s*["']?[A-Za-z0-9 ]{8,}["']?\s*$'''),
}
DIRECTORY_DENY = {"uploads", "backups", "node_modules", "venv", "__pycache__", "secrets", "tests", ".git", "dist"}
BINARY_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".ico", ".woff", ".woff2"}


def load_reviewed_files():
    seen = set()
    for name in MANIFEST.read_text(encoding="utf-8").splitlines():
        if not name or name.startswith("#"):
            continue
        relative = PurePosixPath(name)
        if (relative.is_absolute() or relative.as_posix() != name or ".." in relative.parts or "\\" in name
                or ":" in name or set(relative.parts) & DIRECTORY_DENY or name in seen):
            raise RuntimeError("The deployment manifest contains a forbidden or duplicate path")
        seen.add(name)
        file = ROOT.joinpath(*relative.parts)
        attributes = getattr(file.lstat(), "st_file_attributes", 0)
        if file.resolve(strict=True) != file or not file.is_file() or attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise RuntimeError(f"Manifest entries must be regular files: {name}")
        data = file.read_bytes()
        if relative.suffix.lower() not in BINARY_SUFFIXES:
            for category, pattern in SECRET_PATTERNS.items():
                if pattern.search(data.decode("utf-8-sig")):
                    raise RuntimeError(f"Review likely {category} material in {name}")
        elif not name.startswith(("frontend/src/assets/", "frontend/public/")):
            raise RuntimeError(f"Unexpected binary deployment input: {name}")
        yield name, data


def export(destination: Path):
    files = list(load_reviewed_files())
    destination.mkdir(parents=True, exist_ok=False)
    checksums = []
    for name, data in files:
        file = destination / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(data)
        checksums.append(f"{hashlib.sha256(data).hexdigest()}  {name}")
    (destination / "SHA256SUMS").write_text("\n".join(checksums) + "\n", encoding="utf-8")
    return len(files)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    try:
        count = export(args.destination.resolve())
    except (OSError, UnicodeError, RuntimeError) as error:
        raise SystemExit(f"Export stopped. {error}") from None
    print(f"Exported {count} reviewed files with SHA-256 checksums.")
