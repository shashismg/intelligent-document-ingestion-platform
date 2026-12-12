"""Shared building blocks: split elements into small pieces, pack pieces into chunks."""

import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass

from app.services.chunking.models import ChunkDraft, ChunkSource
from app.services.chunking.tokens import TokenCounter
from app.services.extraction.models import Element, ElementType
from app.services.extraction.tabular import row_text

_SENTENCE_GAP = re.compile(r"(?<=[.!?…。！？])\s+|\n+")  # noqa: RUF001 - full-width punctuation


@dataclass(frozen=True)
class ChunkSizes:
    """In tokens. ``context`` caps the repeated heading or title line of a chunk."""

    target: int
    overlap: int

    def __post_init__(self) -> None:
        if not 0 <= self.overlap < self.target:
            raise ValueError("chunk overlap must be smaller than the chunk size")

    @property
    def context(self) -> int:
        return self.target // 3


@dataclass(frozen=True)
class Piece:
    """The smallest unit a chunk is built from, normally one sentence."""

    text: str
    tokens: int
    gap: str  # separator to the piece before it
    element: Element
    row_start: int | None = None
    row_end: int | None = None

    @property
    def is_heading(self) -> bool:
        return self.element.type == ElementType.HEADING


class ChunkBuilder:
    def __init__(self, counter: TokenCounter, sizes: ChunkSizes) -> None:
        if sizes.target > counter.max_tokens:
            raise ValueError(
                f"chunk size {sizes.target} is above the model limit of {counter.max_tokens} tokens"
            )
        self.counter = counter
        self.sizes = sizes

    def count(self, text: str) -> int:
        return self.counter.count_many([text])[0] if text else 0

    # --- splitting ------------------------------------------------------------------

    def split(self, text: str, limit: int, *, sentences: bool = True) -> list[tuple[str, str]]:
        """Split into (gap, text) parts of at most ``limit`` tokens, at sentence or line ends
        if possible, then between words, and inside a word only when there is no other way."""
        parts = list(_at_gaps(text)) if sentences else _at_lines(text)
        counts = self.counter.count_many([t for _, t in parts])
        result: list[tuple[str, str]] = []
        for (gap, part), tokens in zip(parts, counts, strict=True):
            if tokens <= limit:
                result.append((gap, part))
            else:
                words = self._split_words(part, limit)
                result.extend((gap if i == 0 else " ", w) for i, w in enumerate(words))
        return result

    def _split_words(self, text: str, limit: int) -> list[str]:
        words = text.split()
        counts = self.counter.count_many(words)
        out: list[str] = []
        current: list[str] = []
        size = 0
        for word, tokens in zip(words, counts, strict=True):
            if current and size + tokens > limit:
                out.append(" ".join(current))
                current, size = [], 0
            if tokens > limit:
                out.extend(self._split_chars(word, limit))
            else:
                current.append(word)
                size += tokens
        if current:
            out.append(" ".join(current))
        return out

    def _split_chars(self, text: str, limit: int) -> list[str]:
        if len(text) < 2 or self.count(text) <= limit:
            return [text]
        middle = len(text) // 2
        return self._split_chars(text[:middle], limit) + self._split_chars(text[middle:], limit)

    def pieces(
        self, elements: Sequence[Element], limit: int, *, sentences: bool = True
    ) -> list[Piece]:
        raw: list[tuple[Element, str, str]] = []
        previous: Element | None = None
        for element in elements:
            text = element.text
            if element.type == ElementType.SLIDE_NOTES:
                text = f"Speaker notes: {text}"
            both_items = (
                previous is not None
                and previous.type == element.type
                and element.type in (ElementType.LIST_ITEM, ElementType.TABLE)
            )
            by_line = element.type in (ElementType.CODE, ElementType.TABLE)
            for i, (gap, part) in enumerate(
                self.split(text, limit, sentences=sentences and not by_line)
            ):
                raw.append((element, gap if i else ("\n" if both_items else "\n\n"), part))
            previous = element
        counts = self.counter.count_many([part for _, _, part in raw])
        return [
            Piece(part, tokens, gap, element, element.source.row_start, element.source.row_end)
            for (element, gap, part), tokens in zip(raw, counts, strict=True)
        ]

    # --- packing ----------------------------------------------------------------------

    def fit_context(self, context: str) -> str:
        """Shorten a context line so that it can never crowd out the content."""
        limit = self.sizes.context
        if self.count(context) <= limit:
            return context
        return self._split_words(context, limit)[0]

    def body_budget(self, context: str) -> int:
        return self.sizes.target - self.count(context)

    def pack(
        self, pieces: Sequence[Piece], context: str = "", *, overlap: bool = True
    ) -> list[ChunkDraft]:
        """Fill chunks in order. Whole trailing pieces are repeated as overlap."""
        budget = self.body_budget(context)
        groups: list[list[Piece]] = []
        current: list[Piece] = []
        size = 0
        for piece in pieces:
            if current and size + piece.tokens > budget:
                carried: list[Piece] = []
                while len(current) > 1 and current[-1].is_heading:
                    carried.insert(0, current.pop())  # a heading belongs to what follows it
                groups.append(current)
                if not carried and overlap:
                    carried = _tail(current, self.sizes.overlap)
                while carried and sum(p.tokens for p in carried) + piece.tokens > budget:
                    carried.pop(0)
                current = carried
                size = sum(p.tokens for p in current)
            current.append(piece)
            size += piece.tokens
        if current:
            groups.append(current)
        return [self.draft(g, context) for g in groups]

    def draft(self, pieces: Sequence[Piece], context: str = "") -> ChunkDraft:
        body = pieces[0].text + "".join(p.gap + p.text for p in pieces[1:])
        text = f"{context}\n\n{body}" if context else body
        tokens = self.count(text)
        if tokens > self.counter.max_tokens:
            raise RuntimeError("a chunk is longer than the embedding model can read")
        return ChunkDraft(text=text, token_count=tokens, source=_source(pieces))

    # --- tables -----------------------------------------------------------------------

    def table(self, element: Element, context: str = "") -> list[ChunkDraft]:
        """Whole rows only, every value with its column name, no overlap.

        Only a row that is larger than a chunk by itself is divided, because the embedding
        model would otherwise ignore its end. All its parts keep the same row number.
        """
        table = element.table
        if table is None:
            raise ValueError("not a table")
        budget = self.body_budget(context)
        first = table.first_data_row
        lines = [
            (line, None if first is None else first + i)
            for i, row in enumerate(table.rows)
            if (line := row_text(table.columns, row))
        ]
        counts = self.counter.count_many([line for line, _ in lines])
        rows: list[Piece] = []
        for (line, number), tokens in zip(lines, counts, strict=True):
            parts = [line] if tokens <= budget else self._split_row(line, budget)
            for part in parts:
                size = tokens if len(parts) == 1 else self.count(part)
                rows.append(Piece(part, size, "\n", element, number, number))
        if not rows and table.columns:  # a header without data
            header = " | ".join(c for c in table.columns if c)
            rows = self.pieces([element.model_copy(update={"text": header})], budget)
        return self.pack(rows, context, overlap=False)

    def _split_row(self, line: str, budget: int) -> list[str]:
        out: list[str] = []
        current = ""
        for cell in line.split(" | "):
            joined = f"{current} | {cell}" if current else cell
            if self.count(joined) <= budget:
                current = joined
                continue
            if current:
                out.append(current)
            parts = self._split_words(cell, budget)
            out.extend(parts[:-1])
            current = parts[-1]
        return [*out, current]


def _at_gaps(text: str) -> Iterator[tuple[str, str]]:
    start, gap = 0, ""
    for match in _SENTENCE_GAP.finditer(text):
        if part := text[start : match.start()].strip():
            yield gap, part
            gap = "\n" if "\n" in match.group() else " "
        start = match.end()
    if part := text[start:].strip():
        yield gap, part


def _at_lines(text: str) -> list[tuple[str, str]]:
    return [("\n", line.rstrip()) for line in text.splitlines() if line.strip()]


def _tail(pieces: Sequence[Piece], limit: int) -> list[Piece]:
    tail: list[Piece] = []
    size = 0
    for piece in reversed(pieces[1:]):  # never repeat a complete chunk
        size += piece.tokens
        if size > limit:
            break
        tail.insert(0, piece)
    return tail


def _source(pieces: Sequence[Piece]) -> ChunkSource:
    sources = [p.element.source for p in pieces]
    pages = [s.page for s in sources if s.page]
    starts = [p.row_start for p in pieces if p.row_start]
    ends = [p.row_end for p in pieces if p.row_end]
    return ChunkSource(
        page_start=min(pages, default=None),
        page_end=max(pages, default=None),
        slide=sources[0].slide,
        sheet=sources[0].sheet,
        row_start=min(starts, default=None),
        row_end=max(ends, default=None),
        heading_path=common_path([s.heading_path for s in sources]),
        element_start=min(p.element.index for p in pieces),
        element_end=max(p.element.index for p in pieces),
        ocr=any(p.element.ocr for p in pieces),
    )


def common_path(paths: Sequence[Sequence[str]]) -> list[str]:
    result: list[str] = []
    for level in zip(*paths, strict=False):
        if len(set(level)) != 1:
            break
        result.append(level[0])
    return result
