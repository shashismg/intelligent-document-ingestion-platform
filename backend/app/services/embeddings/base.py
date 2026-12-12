"""Embedding provider interface. A remote provider implements the same protocol and maps
rate limits and timeouts to ``EmbeddingError(transient=True)``."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from app.services.chunking.tokens import TokenCounter


class EmbeddingError(Exception):
    """Messages must not contain document text or credentials."""

    def __init__(self, message: str, *, transient: bool) -> None:
        self.transient = transient
        super().__init__(message)


@dataclass(frozen=True)
class EmbeddingSpace:
    """Vectors are only comparable within one space, so each gets its own collection."""

    provider: str
    model: str
    dimension: int


class EmbeddingProvider(Protocol):
    space: EmbeddingSpace
    batch_size: int
    about: str  # why this model is suitable, for the processing summary

    def token_counter(self) -> TokenCounter: ...

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        """One vector per text, in order. Raises ``EmbeddingError``."""
