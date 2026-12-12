"""Signals, policy selection, chunk boundaries, source metadata and stable IDs."""

import uuid
from collections.abc import Sequence
from itertools import pairwise
from pathlib import Path
from typing import Any

import pytest
from app.services.analysis import DocumentSignals, analyze
from app.services.chunking.chunkers import build_chunker
from app.services.chunking.models import ChunkDraft, PolicyId, chunk_id, to_records
from app.services.chunking.packing import ChunkBuilder, ChunkSizes
from app.services.chunking.selector import PolicySelector, parse_overrides
from app.services.chunking.tokens import TokenizerCounter
from app.services.detection.formats import DocumentFormat as F
from app.services.extraction.models import (
    DocumentStats,
    ElementBuilder,
    ElementType,
    NormalizedDocument,
    SourceLocation,
    TableData,
)
from app.services.extraction.tabular import table_text


class WordCounter:
    """One token per word, so that expected boundaries are easy to see."""

    def __init__(self, max_tokens: int = 510) -> None:
        self.max_tokens = max_tokens

    def count_many(self, texts: Sequence[str]) -> list[int]:
        return [max(len(t.split()), -(-len(t) // 40)) for t in texts]


def document(builder: ElementBuilder, fmt: F = F.MARKDOWN, **stats: Any) -> NormalizedDocument:
    return NormalizedDocument(
        format=fmt,
        extractor_name="t",
        extractor_version="1",
        elements=builder.elements,
        stats=DocumentStats(**stats),
    )


def run(
    policy: PolicyId, doc: NormalizedDocument, target: int = 40, overlap: int = 8
) -> list[ChunkDraft]:
    chunker = build_chunker(policy, ChunkBuilder(WordCounter(), ChunkSizes(target, overlap)))
    chunks = chunker.chunk(doc)
    assert all(0 < c.token_count <= target for c in chunks), [c.token_count for c in chunks]
    return chunks


def sentences(n: int, word: str = "word", size: int = 5) -> str:
    return " ".join(f"{word}{i} " + "x " * (size - 2) + "end." for i in range(n))


def add_table(
    b: ElementBuilder, columns: list[str], rows: list[list[str]], first: int = 2, **where: Any
) -> None:
    b.add(
        ElementType.TABLE,
        table_text(columns, rows),
        SourceLocation(row_start=1, row_end=first + len(rows) - 1, **where),
        table=TableData(columns=columns, rows=rows, first_data_row=first),
    )


# --- policy selection ---------------------------------------------------------------------


def signals(fmt: F = F.PDF, **values: Any) -> DocumentSignals:
    return DocumentSignals(**{"format": fmt, "element_count": 9, "char_count": 900, **values})


@pytest.mark.parametrize(
    "given,policy,rule",
    [
        (signals(F.XLSX), "table_rows", "tabular_format"),
        (signals(F.CSV, heading_count=9, sectioned_ratio=1), "table_rows", "tabular_format"),
        (signals(F.PPTX), "slide", "presentation_format"),
        (signals(ocr_ratio=0.5), "layout_ocr", "mostly_ocr_text"),
        (signals(ocr_ratio=0.9, heading_count=9, sectioned_ratio=1), "layout_ocr", None),
        (signals(ocr_ratio=0.49), "recursive_text", "default"),
        (signals(F.DOCX, heading_count=3, sectioned_ratio=0.5), "section", "clear_headings"),
        (signals(F.DOCX, heading_count=2, sectioned_ratio=1), "recursive_text", "default"),
        (signals(F.DOCX, heading_count=9, sectioned_ratio=0.4), "recursive_text", "default"),
        (signals(F.TXT), "recursive_text", "default"),
    ],
)
def test_policy_rules(given: DocumentSignals, policy: str, rule: str | None) -> None:
    decision = PolicySelector().select(given)
    assert decision.policy == policy and decision.decided_by == "rule"
    assert rule is None or decision.rule == rule
    assert decision.reason and decision.signals == given


def test_override_wins_and_is_recorded() -> None:
    selector = PolicySelector(parse_overrides(" pdf=section, csv=recursive_text ,"))
    decision = selector.select(signals(F.PDF, ocr_ratio=1))
    assert (decision.policy, decision.decided_by) == ("section", "override")
    assert selector.select(signals(F.DOCX)).decided_by == "rule"


@pytest.mark.parametrize("value", ["pdf=magic", "exe=section", "pdf", "=section"])
def test_unknown_override_is_refused(value: str) -> None:
    with pytest.raises(ValueError, match="invalid chunking policy override"):
        parse_overrides(value)


class FakeClassifier:
    def __init__(self, answer: Any) -> None:
        self.answer = answer
        self.calls: list[DocumentSignals] = []

    def classify(self, signals: DocumentSignals) -> Any:
        self.calls.append(signals)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


@pytest.mark.parametrize(
    "answer,outcome",
    [
        ({"policy": "section", "confidence": 0.9}, "accepted"),
        ({"policy": "section", "confidence": 0.3}, "low_confidence"),
        ({"policy": "slide", "confidence": 0.9}, "invalid_answer"),
        ({"policy": "os.system('x')", "confidence": 1}, "invalid_answer"),
        ({"policy": "section", "confidence": 0.9, "code": "x"}, "invalid_answer"),
        ("section", "invalid_answer"),
        (TimeoutError("slow"), "failed"),
    ],
)
def test_classifier_is_constrained_and_falls_back(answer: Any, outcome: str) -> None:
    decision = PolicySelector(classifier=FakeClassifier(answer), classifier_enabled=True).select(
        signals(F.TXT)
    )
    assert decision.classifier == outcome
    assert decision.policy == ("section" if outcome == "accepted" else "recursive_text")


def test_classifier_is_off_by_default_and_skipped_for_structural_formats() -> None:
    fake = FakeClassifier({"policy": "section", "confidence": 1})
    assert PolicySelector(classifier=fake).select(signals()).classifier is None
    enabled = PolicySelector(classifier=fake, classifier_enabled=True)
    assert enabled.select(signals(F.XLSX)).policy == "table_rows"
    assert fake.calls == []
    missing = PolicySelector(classifier_enabled=True).select(signals())
    assert (missing.classifier, missing.policy) == ("unavailable", "recursive_text")


def test_signals_are_numbers_not_text() -> None:
    b = ElementBuilder()
    b.add(ElementType.PARAGRAPH, "Intro secret")
    b.heading("Top secret", 1)
    b.heading("Sub", 2)
    b.add(ElementType.PARAGRAPH, "a" * 24, ocr=True)
    add_table(b, ["k"], [["v" * 33]])
    s = analyze(document(b, F.PDF, page_count=2, ocr_pages=[2], ocr_confidence=0.8))
    assert (s.heading_count, s.heading_depth, s.table_count) == (2, 2, 1)
    assert s.sectioned_ratio == round(60 / 72, 3) and s.table_ratio == 0.5
    assert s.ocr_ratio > 0 and s.ocr_confidence == 0.8 and s.page_count == 2
    assert "secret" not in s.model_dump_json()


# --- recursive text -------------------------------------------------------------------------


def test_prose_overlaps_at_sentence_ends_and_loses_nothing() -> None:
    b = ElementBuilder()
    b.add(ElementType.PARAGRAPH, sentences(12), SourceLocation(page=1))
    b.add(ElementType.PARAGRAPH, sentences(12, "more"), SourceLocation(page=2))
    chunks = run(PolicyId.RECURSIVE_TEXT, document(b))
    assert len(chunks) > 2
    for before, after in pairwise(chunks):
        assert before.text.endswith("end.")
        assert after.text.split("end.")[0] in before.text  # the repeated sentence
    joined = " ".join(c.text for c in chunks)
    assert all(f"word{i} " in joined and f"more{i} " in joined for i in range(12))
    assert chunks[0].source.page_start == 1 and chunks[-1].source.page_end == 2


def test_zero_overlap_repeats_nothing() -> None:
    b = ElementBuilder()
    b.add(ElementType.PARAGRAPH, sentences(30))
    chunks = run(PolicyId.RECURSIVE_TEXT, document(b), overlap=0)
    assert sum(c.token_count for c in chunks) == 150


def test_heading_is_not_left_at_the_end_of_a_chunk() -> None:
    b = ElementBuilder()
    b.add(ElementType.PARAGRAPH, sentences(7))
    b.heading("Next topic", 1)
    b.add(ElementType.PARAGRAPH, sentences(5, "next"))
    chunks = run(PolicyId.RECURSIVE_TEXT, document(b))
    assert "Next topic" not in chunks[0].text
    assert chunks[1].text.startswith("Next topic\n\nnext0")


@pytest.mark.parametrize("text", ["word " * 500, "x" * 9000, "漢字" * 2000])
def test_text_without_sentences_still_respects_the_limit(text: str) -> None:
    b = ElementBuilder()
    b.add(ElementType.PARAGRAPH, text)
    chunks = run(PolicyId.RECURSIVE_TEXT, document(b), overlap=0)
    assert "".join("".join(c.text.split()) for c in chunks) == "".join(text.split())


# --- sections -------------------------------------------------------------------------------


def test_sections_are_not_mixed_and_carry_their_path() -> None:
    b = ElementBuilder()
    b.heading("Guide", 1)
    b.heading("Install", 2)
    b.add(ElementType.PARAGRAPH, sentences(12, "install"))
    b.heading("Run", 2)
    b.add(ElementType.PARAGRAPH, sentences(4, "run"))
    chunks = run(PolicyId.SECTION, document(b))
    assert all(("install" in c.text) != ("run0" in c.text) for c in chunks)
    assert len(chunks) == 3
    assert chunks[0].text.startswith("Guide > Install\n\ninstall0")
    assert chunks[1].text.startswith("Guide > Install\n\n")  # repeated on continuation
    assert chunks[2].text.startswith("Guide > Run\n\nrun0")
    assert chunks[2].source.heading_path == ["Guide", "Run"]


def test_short_siblings_are_merged_with_their_headings() -> None:
    b = ElementBuilder()
    b.heading("FAQ", 1)
    for name in ("One", "Two", "Three"):
        b.heading(name, 2)
        b.add(ElementType.PARAGRAPH, f"Answer {name.lower()}.")
    b.heading("Other", 1)
    b.add(ElementType.PARAGRAPH, "Unrelated.")
    chunks = run(PolicyId.SECTION, document(b))
    assert [c.text for c in chunks] == [
        "FAQ\n\nOne\n\nAnswer one.\n\nTwo\n\nAnswer two.\n\nThree\n\nAnswer three.",
        "Other\n\nUnrelated.",
    ]
    assert chunks[0].source.heading_path == ["FAQ"]


def test_headings_without_text_and_very_long_headings_are_kept() -> None:
    b = ElementBuilder()
    b.add(ElementType.PARAGRAPH, "Preface.")
    b.heading("Appendix", 1)
    b.heading(" ".join(f"long{i}" for i in range(30)), 1)
    b.add(ElementType.PARAGRAPH, "Body.")
    text = "\n".join(c.text for c in run(PolicyId.SECTION, document(b)))
    assert all(x in text for x in ("Preface.", "Appendix", "long29", "Body."))


# --- tables -----------------------------------------------------------------------------------


def test_rows_stay_whole_with_column_names_and_row_numbers() -> None:
    b = ElementBuilder()
    b.add(ElementType.PARAGRAPH, "Budget 2026", SourceLocation(sheet="Costs", row_start=1))
    rows = [[f"Team{i}", str(i * 10)] for i in range(20)]
    add_table(b, ["Team", "Amount"], rows, first=3, sheet="Costs")
    chunks = run(PolicyId.TABLE_ROWS, document(b, F.XLSX))
    assert len(chunks) > 1
    seen: list[str] = []
    for c in chunks:
        head, body = c.text.split("\n\n")
        assert head == "Sheet: Costs\nBudget 2026"
        lines = body.split("\n")
        seen += lines
        assert (c.source.row_end or 0) - (c.source.row_start or 0) + 1 == len(lines)
        assert c.source.sheet == "Costs"
    assert seen == [f"Team: Team{i} | Amount: {i * 10}" for i in range(20)]  # no overlap
    assert chunks[0].source.row_start == 3 and chunks[-1].source.row_end == 22


def test_row_larger_than_a_chunk_is_divided_not_cut_off() -> None:
    b = ElementBuilder()
    note = " ".join(f"n{i}" for i in range(90))
    add_table(b, ["Id", "Note"], [["1", "short"], ["2", note], ["3", "short"]])
    chunks = run(PolicyId.TABLE_ROWS, document(b, F.CSV))
    words = " ".join(c.text for c in chunks).split()
    assert all(f"n{i}" in words for i in range(90))
    assert {3} == {r for c in chunks[1:3] for r in (c.source.row_start, c.source.row_end)}


def test_sheets_are_separate_and_text_without_table_is_kept() -> None:
    b = ElementBuilder()
    add_table(b, ["A"], [["1"]], sheet="One")
    b.add(ElementType.PARAGRAPH, "Only a note", SourceLocation(sheet="Two", row_start=1, row_end=1))
    chunks = run(PolicyId.TABLE_ROWS, document(b, F.XLSX))
    assert [c.text for c in chunks] == ["Sheet: One\n\nA: 1", "Sheet: Two\n\nOnly a note"]


@pytest.mark.parametrize("policy", [PolicyId.SECTION, PolicyId.RECURSIVE_TEXT])
def test_tables_in_prose_are_separate_chunks(policy: PolicyId) -> None:
    b = ElementBuilder()
    b.heading("Limits", 1)
    b.add(ElementType.PARAGRAPH, "Before.")
    add_table(b, ["Meal", "Max"], [["Lunch", "20"]], page=1)
    b.add(ElementType.PARAGRAPH, "After.")
    texts = [c.text for c in run(policy, document(b))]
    assert "Limits\n\nMeal: Lunch | Max: 20" in texts and len(texts) == 3


# --- slides and OCR -----------------------------------------------------------------------------


def test_slides_are_never_merged_and_long_ones_repeat_the_title() -> None:
    b = ElementBuilder()
    for n, body in ((1, "Short."), (2, sentences(12)), (3, "")):
        b.reset_headings()
        b.heading(f"Title {n}", 1, SourceLocation(slide=n))
        if body:
            b.add(ElementType.PARAGRAPH, body, SourceLocation(slide=n))
    b.add(ElementType.SLIDE_NOTES, "Say hello.", SourceLocation(slide=3))
    chunks = run(PolicyId.SLIDE, document(b, F.PPTX))
    assert chunks[0].text == "Title 1\n\nShort."
    assert chunks[-1].text == "Title 3\n\nSpeaker notes: Say hello."
    middle = [c for c in chunks if c.source.slide == 2]
    assert len(middle) > 1 and all(c.text.startswith("Title 2\n\n") for c in middle)


def test_ocr_chunks_stay_on_their_page_and_are_marked() -> None:
    b = ElementBuilder()
    for page in (1, 2):
        b.add(ElementType.OCR_TEXT, "a b c " * 20, SourceLocation(page=page), ocr=True)
    chunks = run(PolicyId.LAYOUT_OCR, document(b, F.PDF))
    assert len(chunks) == 4
    assert all(c.source.page_start == c.source.page_end and c.source.ocr for c in chunks)


# --- every policy handles every document; identity --------------------------------------------


@pytest.mark.parametrize("policy", list(PolicyId))
def test_no_policy_drops_content(policy: PolicyId) -> None:
    b = ElementBuilder()
    b.add(ElementType.PARAGRAPH, "alpha")
    b.heading("bravo", 1)
    b.add(ElementType.LIST_ITEM, "charlie")
    add_table(b, ["delta"], [["echo"], ["foxtrot"]])
    b.add(ElementType.CODE, "golf\n  hotel")
    b.heading("india", 2)
    b.add(ElementType.SLIDE_NOTES, "juliett")
    text = "\n".join(c.text for c in run(policy, document(b)))
    for word in [
        "alpha",
        "bravo",
        "charlie",
        "delta",
        "echo",
        "foxtrot",
        "golf",
        "hotel",
        "india",
        "juliett",
    ]:
        assert word in text, (policy, word)


def test_ids_are_stable_and_depend_on_every_part() -> None:
    tenant, doc = uuid.UUID(int=1), uuid.UUID(int=2)
    base = chunk_id(tenant, doc, PolicyId.SECTION, "1", 0)
    # Pinned: a change here would orphan every vector that is already stored.
    assert str(base) == "5d6a15dc-9604-51a0-97dc-82077a0c2f13"
    others = {
        chunk_id(uuid.UUID(int=3), doc, PolicyId.SECTION, "1", 0),
        chunk_id(tenant, uuid.UUID(int=3), PolicyId.SECTION, "1", 0),
        chunk_id(tenant, doc, PolicyId.SLIDE, "1", 0),
        chunk_id(tenant, doc, PolicyId.SECTION, "2", 0),
        chunk_id(tenant, doc, PolicyId.SECTION, "1", 1),
    }
    assert len(others) == 5 and base not in others

    b = ElementBuilder()
    b.add(ElementType.PARAGRAPH, sentences(30))
    first, second = (
        to_records(
            run(PolicyId.RECURSIVE_TEXT, document(b)),
            tenant_id=tenant, document_id=doc, policy=PolicyId.RECURSIVE_TEXT,
        )
        for _ in range(2)
    )  # fmt: skip
    assert first == second
    assert [c.index for c in first] == list(range(len(first)))
    assert len({c.id for c in first}) == len(first)


def test_chunk_sizes_are_validated() -> None:
    with pytest.raises(ValueError, match="overlap"):
        ChunkSizes(10, 10)
    with pytest.raises(ValueError, match="model limit"):
        ChunkBuilder(WordCounter(max_tokens=20), ChunkSizes(21, 0))


def test_real_tokenizer_counts_beyond_the_model_limit() -> None:
    tokenizers = pytest.importorskip("tokenizers")
    files = list(Path("models_cache/embeddings").glob("**/snapshots/*/tokenizer.json"))
    if not files:
        pytest.skip("models missing (run: python -m app.fetch_models)")
    tokenizer = tokenizers.Tokenizer.from_file(str(files[0]))
    tokenizer.enable_truncation(512)
    with pytest.raises(ValueError, match="truncation"):
        TokenizerCounter(tokenizer, 510)
    tokenizer.no_truncation()
    tokenizer.no_padding()
    counter = TokenizerCounter(tokenizer, 510)
    assert counter.count_many(["hello world", "hello " * 900]) == [2, 900]
    assert counter.count_many(["z" * 1200])[0] >= 100

    b = ElementBuilder()
    b.add(ElementType.PARAGRAPH, "Déjà-vu, e-mail & co. costs 1,234.50 (approx.)! " * 200)
    chunker = build_chunker(PolicyId.RECURSIVE_TEXT, ChunkBuilder(counter, ChunkSizes(400, 50)))
    chunks = chunker.chunk(document(b))
    assert len(chunks) > 5 and all(300 < c.token_count <= 400 for c in chunks[:-1])
