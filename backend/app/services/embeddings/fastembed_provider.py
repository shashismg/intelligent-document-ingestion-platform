"""Local ONNX embeddings on the CPU. No text leaves the process."""

from collections.abc import Sequence
from typing import Any

from fastembed import TextEmbedding
from tokenizers import Tokenizer

from app.services.chunking.tokens import TokenCounter, TokenizerCounter
from app.services.embeddings.base import EmbeddingError, EmbeddingSpace


def _about(model: str) -> str:
    """Facts from the library's own model list."""
    info: dict[str, Any] = next(
        (m for m in TextEmbedding.list_supported_models() if m["model"] == model), {}
    )
    size = info.get("size_in_GB")
    download = f" ({size * 1000:.0f} MB)" if size else ""
    text = (
        f"The model{download} runs on this server, so no document text is sent to an outside "
        "service."
    )
    if "English" in info.get("description", ""):
        text += " It is made for English text."
    return text


class FastEmbedProvider:
    def __init__(
        self,
        model: str,
        *,
        cache_dir: str | None = None,
        batch_size: int = 32,
        threads: int | None = None,
    ) -> None:
        try:
            dimension = TextEmbedding.get_embedding_size(model)
        except ValueError:
            raise ValueError(f"unknown embedding model: {model}") from None
        self.space = EmbeddingSpace("fastembed", model, dimension)
        self.batch_size = batch_size
        self.about = _about(model)
        self._cache_dir = cache_dir
        self._threads = threads
        self._model: Any = None
        self._counter: TokenCounter | None = None

    def _load(self) -> Any:
        if self._model is None:
            try:
                self._model = TextEmbedding(
                    self.space.model,
                    cache_dir=self._cache_dir,
                    threads=self._threads,
                    # With a prepared directory, never download while processing documents.
                    local_files_only=self._cache_dir is not None,
                )
            except Exception as exc:
                raise EmbeddingError(
                    f"could not load the model ({type(exc).__name__})", transient=False
                ) from exc
        return self._model

    def token_counter(self) -> TokenCounter:
        if self._counter is None:
            own: Tokenizer = self._load().model.tokenizer
            limit = own.truncation["max_length"] if own.truncation else 512
            # A copy: switching truncation off on the model's tokenizer would break it.
            tokenizer = Tokenizer.from_str(own.to_str())
            tokenizer.no_truncation()
            tokenizer.no_padding()
            special = tokenizer.num_special_tokens_to_add(False)
            self._counter = TokenizerCounter(tokenizer, limit - special)
        return self._counter

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        model = self._load()
        try:
            vectors = model.embed(list(texts), batch_size=self.batch_size)
            return [[float(x) for x in v] for v in vectors]
        except Exception as exc:
            raise EmbeddingError(f"embedding failed ({type(exc).__name__})", transient=False) from (
                exc
            )
