"""Token counting in the units of the embedding model."""

from collections.abc import Sequence
from typing import Any, Protocol

# Some tokenizers map a very long "word" to one unknown token. Assume at least one token
# per this many characters, so that such text still ends up in chunks of a sensible size.
_MAX_CHARS_PER_TOKEN = 12


class TokenCounter(Protocol):
    max_tokens: int  # most tokens the model reads from one text

    def count_many(self, texts: Sequence[str]) -> list[int]: ...


class TokenizerCounter:
    """Counts with a Hugging Face ``tokenizers.Tokenizer``.

    The tokenizer must not truncate, otherwise every long text would appear to fit.
    """

    def __init__(self, tokenizer: Any, max_tokens: int) -> None:
        if tokenizer.truncation is not None:
            raise ValueError("token counting needs a tokenizer without truncation")
        self._tokenizer = tokenizer
        self.max_tokens = max_tokens

    def count_many(self, texts: Sequence[str]) -> list[int]:
        encodings = self._tokenizer.encode_batch(list(texts), add_special_tokens=False)
        return [
            max(len(e.ids), -(-len(t) // _MAX_CHARS_PER_TOKEN))
            for t, e in zip(texts, encodings, strict=True)
        ]
