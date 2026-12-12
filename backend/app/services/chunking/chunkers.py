"""One chunker per policy. Each accepts any document, so an override can never drop content."""

from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from itertools import groupby
from typing import Protocol

from app.services.chunking.models import ChunkDraft, PolicyId
from app.services.chunking.packing import ChunkBuilder
from app.services.extraction.models import Element, ElementType, NormalizedDocument

PATH_SEPARATOR = " > "


class Chunker(Protocol):
    def chunk(self, doc: NormalizedDocument) -> list[ChunkDraft]: ...


def _runs(elements: Sequence[Element]) -> Iterator[tuple[bool, list[Element]]]:
    """Alternate between runs of text and runs of tables, in reading order."""
    for is_table, run in groupby(elements, key=lambda e: e.type == ElementType.TABLE):
        yield is_table, list(run)


class RecursiveTextChunker:
    """Prose without reliable structure: paragraphs, then sentences, then words."""

    def __init__(self, builder: ChunkBuilder) -> None:
        self.b = builder

    def chunk(self, doc: NormalizedDocument) -> list[ChunkDraft]:
        out: list[ChunkDraft] = []
        for is_table, run in _runs(doc.elements):
            if is_table:
                for e in run:
                    path = self.b.fit_context(PATH_SEPARATOR.join(e.source.heading_path))
                    out.extend(self.b.table(e, path))
            else:
                out.extend(self.b.pack(self.b.pieces(run, self.b.sizes.target)))
        return out


@dataclass
class _Section:
    path: list[str]  # ends with its own heading
    body: list[Element]  # starts with its own heading, if it has one

    @property
    def only_heading(self) -> bool:
        return len(self.body) == 1 and _is_heading(self.body[0])


class SectionChunker:
    """Never mixes unrelated sections, and starts every chunk with its heading path."""

    def __init__(self, builder: ChunkBuilder) -> None:
        self.b = builder

    def chunk(self, doc: NormalizedDocument) -> list[ChunkDraft]:
        out: list[ChunkDraft] = []
        for group in self._merge_small(_sections(doc)):
            path = group[0].path
            elements = [e for section in group for e in section.body]
            full = PATH_SEPARATOR.join(path)
            context = self.b.fit_context(full)
            if len(group) > 1 or group[0].only_heading or context != full:
                # The headings stay in the text; the context names what is above them.
                context = self.b.fit_context(PATH_SEPARATOR.join(path[:-1]))
            elif _is_heading(elements[0]):
                elements = elements[1:]
            budget = self.b.body_budget(context)
            for is_table, run in _runs(elements):
                if is_table:
                    for e in run:
                        out.extend(self.b.table(e, context))
                else:
                    out.extend(self.b.pack(self.b.pieces(run, budget), context))
        return out

    def _merge_small(self, sections: list[_Section]) -> list[list[_Section]]:
        """Join short neighbours below the same parent, so that a list of two-line sections
        does not become a list of meaningless chunks."""
        target = self.b.sizes.target
        groups: list[list[_Section]] = []
        total = 0
        mergeable = False  # whether the last group may grow
        for section in sections:
            size = sum(self.b.counter.count_many([e.text for e in section.body]))
            small = (
                size < target // 4
                and bool(section.path)
                and not any(e.type == ElementType.TABLE for e in section.body)
            )
            if (
                small
                and mergeable
                and total + size <= target // 2
                and groups[-1][0].path[:-1] == section.path[:-1]
            ):
                groups[-1].append(section)
                total += size
            else:
                groups.append([section])
                total, mergeable = size, small
        return groups


def _sections(doc: NormalizedDocument) -> list[_Section]:
    sections: list[_Section] = []
    for e in doc.elements:
        if _is_heading(e) or not sections:
            sections.append(_Section(e.source.heading_path, [e]))
        else:
            sections[-1].body.append(e)
    result: list[_Section] = []
    for i, section in enumerate(sections):
        below = sections[i + 1].path if i + 1 < len(sections) else []
        depth = len(section.path)
        if section.only_heading and len(below) > depth and below[:depth] == section.path:
            continue  # this heading appears in the path of the section below it
        result.append(section)
    return result


class SlideChunker:
    """A slide stays one chunk if it fits. Its title introduces every part."""

    def __init__(self, builder: ChunkBuilder) -> None:
        self.b = builder

    def chunk(self, doc: NormalizedDocument) -> list[ChunkDraft]:
        out: list[ChunkDraft] = []
        for _, group in groupby(doc.elements, key=lambda e: e.source.slide):
            elements = list(group)
            title = ""
            if _is_heading(elements[0]) and len(elements) > 1:
                title = self.b.fit_context(elements[0].text)
                if title == elements[0].text:
                    elements = elements[1:]
            budget = self.b.body_budget(title)
            pieces = self.b.pieces(elements, budget)
            if sum(p.tokens for p in pieces) <= budget:
                out.extend(self.b.pack(pieces, title))
                continue
            for is_table, run in _runs(elements):
                if is_table:
                    for e in run:
                        out.extend(self.b.table(e, title))
                else:
                    out.extend(self.b.pack(self.b.pieces(run, budget), title))
        return out


class LayoutOcrChunker:
    """Recognised text: page by page and region by region. Sentence ends are unreliable in
    OCR output, so regions are only divided at lines and words."""

    def __init__(self, builder: ChunkBuilder) -> None:
        self.b = builder

    def chunk(self, doc: NormalizedDocument) -> list[ChunkDraft]:
        out: list[ChunkDraft] = []
        for _, group in groupby(doc.elements, key=lambda e: e.source.page):
            for is_table, run in _runs(list(group)):
                if is_table:
                    for e in run:
                        out.extend(self.b.table(e))
                else:
                    # Small pieces, so that overlap can repeat the end of a region.
                    limit = max(1, self.b.sizes.overlap or self.b.sizes.target)
                    out.extend(self.b.pack(self.b.pieces(run, limit, sentences=False)))
        return out


class TableRowsChunker:
    """Sheets and CSV: groups of whole rows. Sheet name and title lines are repeated."""

    def __init__(self, builder: ChunkBuilder) -> None:
        self.b = builder

    def chunk(self, doc: NormalizedDocument) -> list[ChunkDraft]:
        out: list[ChunkDraft] = []
        for sheet, group in groupby(doc.elements, key=lambda e: e.source.sheet):
            elements = list(group)
            titles: list[Element] = []
            for e in elements:
                if e.type != ElementType.TABLE:
                    titles.append(e)
                    continue
                # Only short lines directly above a table are its title.
                context = self._context(sheet, titles)
                if self.b.count(context) > self.b.sizes.context:
                    out.extend(self._text(sheet, titles))
                    context = self._context(sheet, [])
                out.extend(self.b.table(e, self.b.fit_context(context)))
                titles = []
            out.extend(self._text(sheet, titles))
        return out

    @staticmethod
    def _context(sheet: str | None, titles: list[Element]) -> str:
        lines = [f"Sheet: {sheet}"] if sheet else []
        return "\n".join([*lines, *(t.text for t in titles)])

    def _text(self, sheet: str | None, elements: list[Element]) -> list[ChunkDraft]:
        if not elements:
            return []
        context = self.b.fit_context(self._context(sheet, []))
        return self.b.pack(self.b.pieces(elements, self.b.body_budget(context)), context)


def _is_heading(element: Element) -> bool:
    return element.type == ElementType.HEADING


_CHUNKERS: dict[PolicyId, type[Chunker]] = {
    PolicyId.TABLE_ROWS: TableRowsChunker,
    PolicyId.SLIDE: SlideChunker,
    PolicyId.LAYOUT_OCR: LayoutOcrChunker,
    PolicyId.SECTION: SectionChunker,
    PolicyId.RECURSIVE_TEXT: RecursiveTextChunker,
}


def build_chunker(policy: PolicyId, builder: ChunkBuilder) -> Chunker:
    return _CHUNKERS[policy](builder)  # type: ignore[call-arg]
