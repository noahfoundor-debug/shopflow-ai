"""Read-only static file whitelist for apps/web (BE02).

Whitelist is derived from the actual workbench page modules in frontend
commit current (apps/web/index.html, apps/web/styles.css and the exact
modules imported by index.html -> src/app.js -> ./api.js/contract.js/
placeholder.js/sha256.js/slots.js/store.js). Everything else (README.md,
package.json, tests/**, unlisted src files, assets, hidden files and
dependency directories) is never served.
"""
import re
from pathlib import Path
from urllib.parse import unquote

# Exact relative paths referenced/loaded by the current workbench page.
STATIC_WHITELIST = frozenset({
    "index.html",
    "styles.css",
    "src/app.js",
    "src/mock.js",
    "src/playback.js",
    "src/api.js",
    "src/contract.js",
    "src/placeholder.js",
    "src/sha256.js",
    "src/slots.js",
    "src/store.js",
})


def is_whitelisted(relative_path):
    """Return True only for an explicitly whitelisted workbench file."""
    if not isinstance(relative_path, str) or not relative_path:
        return False
    if "\\" in relative_path or "\x00" in relative_path or relative_path.startswith("/"):
        return False
    if relative_path not in STATIC_WHITELIST:
        return False
    return True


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
