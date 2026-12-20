"""Read-only static file whitelist for apps/web (BE02 phase 2).

Only workbench files explicitly whitelisted here are served. Test scripts,
hidden files, dependency/script directories and path traversal attempts are
never served.
"""
import re
from pathlib import Path
from urllib.parse import unquote

# Exact relative paths allowed at the root of apps/web.
# The current apps/web tree only contains README.md; the remaining names are
# the conventional workbench entry files and are harmless if absent.
STATIC_EXACT_WHITELIST = frozenset({
    "README.md",
    "index.html",
    "app.js",
    "styles.css",
    "style.css",
    "favicon.ico",
    "manifest.json",
    "robots.txt",
})

ASSET_DIR = "assets"
ASSET_EXTS = frozenset({
    ".css", ".svg", ".png", ".jpg", ".jpeg", ".webp", ".gif",
    ".ico", ".woff", ".woff2", ".ttf",
})
BLOCKED_SEGMENTS = frozenset({
    "scripts", "script", "node_modules", ".git", "tests", "test",
    "dist", "src", "__pycache__",
})


def is_whitelisted(relative_path):
    """Return True only for an explicitly allowed relative workbench path."""
    if not isinstance(relative_path, str) or not relative_path:
        return False
    if "\\" in relative_path or "\x00" in relative_path or relative_path.startswith("/"):
        return False
    parts = relative_path.split("/")
    if any(part in ("", ".", "..") for part in parts):
        return False
    if any(part.startswith(".") for part in parts):
        return False
    lowered = [part.lower() for part in parts]
    if any(part in BLOCKED_SEGMENTS for part in lowered):
        return False
    if any("test" in part for part in lowered):
        return False
    if len(parts) == 1:
        return parts[0] in STATIC_EXACT_WHITELIST
    if parts[0] == ASSET_DIR and len(parts) >= 2:
        filename = parts[-1]
        return Path(filename).suffix.lower() in ASSET_EXTS
    return False


def _is_traversal(raw_rest):
    if "\\" in raw_rest or "\x00" in raw_rest:
        return True
    decoded = raw_rest
    for _ in range(3):
        next_value = unquote(decoded)
        if next_value == decoded:
            break
        decoded = next_value
    if "\\" in decoded or "\x00" in decoded:
        return True
    if decoded.startswith("/") or re.match(r"^[A-Za-z]:", decoded):
        return True
    if any(seg == ".." or ":" in seg for seg in decoded.split("/")):
        return True
    return False


def resolve_web_path(web_root, raw_path):
    """Resolve a raw URL path under /web/ to a whitelisted regular file.

    Returns (status, resolved_path_or_None):
      200 -> allowed existing regular file
      403 -> traversal / absolute path / escape attempt
      404 -> not whitelisted, missing, directory, symlink or outside root
    """
    root = Path(web_root).resolve()
    if not isinstance(raw_path, str) or not raw_path.startswith("/web/"):
        return 404, None
    raw_rest = raw_path[len("/web/"):]
    if not raw_rest or raw_rest.endswith("/"):
        return 404, None
    if _is_traversal(raw_rest):
        return 403, None
    decoded = raw_rest
    for _ in range(3):
        next_value = unquote(decoded)
        if next_value == decoded:
            break
        decoded = next_value
    if decoded.startswith("/") or decoded.endswith("/"):
        return 403, None
    if not is_whitelisted(decoded):
        return 404, None
    if not root.is_dir():
        return 404, None
    candidate = root.joinpath(*decoded.split("/"))
    try:
        if candidate.is_symlink():
            return 404, None
        resolved = candidate.resolve(strict=True)
        resolved.relative_to(root)
    except (FileNotFoundError, RuntimeError, OSError, ValueError):
        return 404, None
    if not resolved.is_file():
        return 404, None
    return 200, resolved
