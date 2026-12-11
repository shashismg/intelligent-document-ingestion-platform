"""Display-name sanitisation. Filenames are never used for storage paths."""

import unicodedata

MAX_DISPLAY_NAME = 200
_FALLBACK = "unnamed"


def sanitize_display_name(raw: str | None) -> str:
    """Return a safe display name: last path component, no control/format characters
    (including bidi overrides), NFC-normalised, trimmed and length-limited."""
    if not raw:
        return _FALLBACK
    name = unicodedata.normalize("NFC", raw)
    name = name.replace("\\", "/").rsplit("/", 1)[-1]
    name = "".join(ch for ch in name if unicodedata.category(ch) not in ("Cc", "Cf", "Zl", "Zp"))
    name = name.strip().strip(".").strip()
    if not name:
        return _FALLBACK
    if len(name) > MAX_DISPLAY_NAME:
        dot = name.rfind(".")
        ext = name[dot:] if dot > 0 and len(name) - dot <= 10 else ""
        name = name[: MAX_DISPLAY_NAME - len(ext)] + ext
    return name
