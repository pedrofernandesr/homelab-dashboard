"""Static file serving for frontend/ with strict MIME types and path traversal protection."""

from pathlib import Path
from urllib.parse import unquote
import mimetypes

from backend.config import BASE_DIR, FRONTEND_DIR

MIME_MAP: dict[str, str] = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".woff2": "font/woff2",
    ".woff": "font/woff",
    ".ttf": "font/ttf",
    ".ico": "image/x-icon",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".txt": "text/plain; charset=utf-8",
}


def guess_mime_type(file_path: Path) -> str:
    """Resolve explicit MIME type for static frontend assets."""
    ext = file_path.suffix.lower()
    if ext in MIME_MAP:
        return MIME_MAP[ext]
    guessed, _ = mimetypes.guess_type(str(file_path))
    return guessed or "application/octet-stream"


def resolve_static_file(raw_url_path: str) -> tuple[Path | None, str]:
    """Safely resolve a URL path inside frontend/ while blocking traversal and dotfiles."""
    decoded = unquote(raw_url_path or "/")
    if "\x00" in decoded or "\\" in decoded:
        return None, ""

    clean_path = "/index.html" if decoded == "/" else decoded
    segments = [seg for seg in clean_path.split("/") if seg]
    if not segments:
        segments = ["index.html"]

    for seg in segments:
        if seg in (".", "..") or seg.startswith("."):
            return None, ""

    if FRONTEND_DIR.is_dir():
        try:
            root_resolved = FRONTEND_DIR.resolve()
            candidate = root_resolved.joinpath(*segments).resolve()
            if not candidate.is_relative_to(root_resolved) or not candidate.is_file():
                return None, ""
            return candidate, guess_mime_type(candidate)
        except OSError:
            return None, ""

    # Legacy fallback before frontend/ directory exists: expose ONLY root index.html
    if segments == ["index.html"]:
        legacy = (BASE_DIR / "index.html").resolve()
        if legacy.is_file():
            return legacy, guess_mime_type(legacy)

    return None, ""
