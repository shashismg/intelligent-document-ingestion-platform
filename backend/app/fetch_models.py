"""Download every model the worker needs, so that it never downloads at runtime.

    uv run --group worker python -m app.fetch_models [directory]      # default: models_cache

Contents: Docling layout and table models, Tesseract language data, the embedding model.
Run once for host development. The worker image runs it at build time.
Only model files are requested; no document or project data is sent.
"""

import hashlib
import sys
import urllib.request
from pathlib import Path

from app.core.config import get_settings

TESSDATA_URL = "https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/4.1.0/{}.traineddata"
# Known checksums. Other languages are downloaded from the same pinned tag without one.
TESSDATA_SHA256 = {
    "eng": "7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2",
    "osd": "9cf5d576fcc47564f11265841e5ca839001e7e6f38ff7f7aacf46d15a96b00ff",
}


def fetch_tessdata(target: Path, languages: list[str]) -> None:
    target.mkdir(parents=True, exist_ok=True)
    for language in dict.fromkeys([*languages, "osd"]):  # osd = orientation detection
        path = target / f"{language}.traineddata"
        if not path.exists():
            with urllib.request.urlopen(TESSDATA_URL.format(language), timeout=120) as response:  # noqa: S310 - fixed https host
                data = response.read()
            path.write_bytes(data)
        expected = TESSDATA_SHA256.get(language)
        if expected and hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            path.unlink()
            raise SystemExit(f"checksum mismatch for {path.name}; the file was removed")
        print(f"tessdata {language}: ready")


def fetch_docling(target: Path) -> None:
    from docling.utils.model_downloader import download_models

    target.mkdir(parents=True, exist_ok=True)
    download_models(
        output_dir=target,
        with_layout=True,
        with_tableformer=True,
        with_form_field_classifier=False,
        with_code_formula=False,
        with_picture_classifier=False,
        with_rapidocr=False,
    )
    print("docling layout and table models: ready")


def fetch_embedding(target: Path, model: str) -> None:
    from fastembed import TextEmbedding

    target.mkdir(parents=True, exist_ok=True)
    TextEmbedding(model, cache_dir=str(target))
    print(f"embedding model {model}: ready")


def main() -> int:
    settings = get_settings()
    root = Path(sys.argv[1] if len(sys.argv) > 1 else "models_cache").resolve()
    fetch_tessdata(root / "tessdata", settings.ocr_language_list)
    fetch_docling(root / "docling")
    fetch_embedding(root / "embeddings", settings.embedding_model)
    print(f"\nDOCLING_ARTIFACTS_PATH={root / 'docling'}")
    print(f"TESSDATA_PATH={root / 'tessdata'}")
    print(f"EMBEDDING_CACHE_PATH={root / 'embeddings'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
