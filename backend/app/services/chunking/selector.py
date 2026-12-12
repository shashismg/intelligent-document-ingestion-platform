"""Chooses the chunking policy and records why.

Order: administrator override, fixed rules, and only where the rules leave a real choice an
optional classifier. A classifier sees the numeric signals, never document text, and can
only name one of the allowed policies.
"""

import logging
from collections.abc import Mapping
from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.services.analysis import DocumentSignals
from app.services.chunking.models import POLICY_VERSION, PolicyId
from app.services.detection.formats import DocumentFormat as F

logger = logging.getLogger(__name__)

OCR_RATIO = 0.5
MIN_HEADINGS = 3
SECTIONED_RATIO = 0.5
MIN_CLASSIFIER_CONFIDENCE = 0.7


class PolicyDecision(BaseModel):
    """Stored with the document and shown in the portal."""

    model_config = ConfigDict(extra="forbid")

    policy: PolicyId
    policy_version: str = POLICY_VERSION
    decided_by: Literal["override", "rule", "classifier"]
    rule: str
    reason: str
    signals: DocumentSignals
    classifier: str | None = None  # outcome when a classifier was asked


class ClassifierSuggestion(BaseModel):
    """The only accepted answer. Anything else falls back to the rules."""

    model_config = ConfigDict(extra="forbid")

    policy: Literal["section", "recursive_text"]
    confidence: float = Field(ge=0, le=1)


class PolicyClassifier(Protocol):
    """Integration point for a model-based classifier. None is shipped."""

    def classify(self, signals: DocumentSignals) -> Any: ...


def parse_overrides(value: str) -> dict[F, PolicyId]:
    """Parse ``"pdf=section,docx=recursive_text"``. Unknown names stop the start-up."""
    result: dict[F, PolicyId] = {}
    for item in filter(None, (p.strip() for p in value.split(","))):
        name, _, policy = item.partition("=")
        try:
            result[F(name.strip())] = PolicyId(policy.strip())
        except ValueError:
            raise ValueError(f"invalid chunking policy override: {item!r}") from None
    return result


def _default_reason(s: DocumentSignals) -> str:
    if s.heading_count == 0:
        found = "The document has no headings"
    elif s.heading_count < MIN_HEADINGS:
        found = f"The document has only {s.heading_count} heading(s)"
    else:
        found = f"Only {s.sectioned_ratio:.0%} of the text is below a heading"
    return (
        f"{found}, too little structure to divide it by section. Chunks follow paragraphs and "
        "sentences, with a short overlap so that context is not lost at the borders."
    )


class PolicySelector:
    def __init__(
        self,
        overrides: Mapping[F, PolicyId] | None = None,
        classifier: PolicyClassifier | None = None,
        classifier_enabled: bool = False,
    ) -> None:
        self.overrides = dict(overrides or {})
        self.classifier = classifier
        self.classifier_enabled = classifier_enabled

    def select(self, s: DocumentSignals) -> PolicyDecision:
        if policy := self.overrides.get(s.format):
            return PolicyDecision(
                policy=policy,
                decided_by="override",
                rule="format_override",
                reason=f"An administrator set this policy for {s.format.value} files.",
                signals=s,
            )
        policy, rule, reason = self._rule(s)
        decision = PolicyDecision(
            policy=policy, decided_by="rule", rule=rule, reason=reason, signals=s
        )
        if self.classifier_enabled and policy in (PolicyId.SECTION, PolicyId.RECURSIVE_TEXT):
            return self._classify(decision)
        return decision

    @staticmethod
    def _rule(s: DocumentSignals) -> tuple[PolicyId, str, str]:
        if s.format in (F.XLSX, F.CSV):
            return (
                PolicyId.TABLE_ROWS,
                "tabular_format",
                "A table row only makes sense as a whole and with its column names. Chunks are "
                "groups of complete rows. Only a row too long for one chunk is divided.",
            )
        if s.format == F.PPTX:
            return (
                PolicyId.SLIDE,
                "presentation_format",
                "A slide normally covers one idea, so every slide is its own chunk. Long slides "
                "are divided, and each part repeats the slide title.",
            )
        if s.ocr_ratio >= OCR_RATIO:
            return (
                PolicyId.LAYOUT_OCR,
                "mostly_ocr_text",
                f"{s.ocr_ratio:.0%} of the text was recognised from images. Sentence ends are "
                "unreliable in such text, so chunks follow the page and its text regions.",
            )
        if s.heading_count >= MIN_HEADINGS and s.sectioned_ratio >= SECTIONED_RATIO:
            return (
                PolicyId.SECTION,
                "clear_headings",
                f"The document has {s.heading_count} headings, and {s.sectioned_ratio:.0%} of the "
                "text is below one. Chunks follow these sections and start with the heading "
                "path, so each one keeps its topic.",
            )
        return (
            PolicyId.RECURSIVE_TEXT,
            "default",
            _default_reason(s),
        )

    def _classify(self, fallback: PolicyDecision) -> PolicyDecision:
        def keep(outcome: str) -> PolicyDecision:
            return fallback.model_copy(update={"classifier": outcome})

        if self.classifier is None:
            return keep("unavailable")
        try:
            raw = self.classifier.classify(fallback.signals)
            suggestion = ClassifierSuggestion.model_validate(raw)
        except ValidationError:
            return keep("invalid_answer")
        except Exception as exc:
            logger.warning(
                "policy classifier failed", extra={"fields": {"exc_type": type(exc).__name__}}
            )
            return keep("failed")
        if suggestion.confidence < MIN_CLASSIFIER_CONFIDENCE:
            return keep("low_confidence")
        return fallback.model_copy(
            update={
                "policy": PolicyId(suggestion.policy),
                "decided_by": "classifier",
                "rule": "classifier",
                "reason": f"Suggested by the classifier ({suggestion.confidence:.0%} confident).",
                "classifier": "accepted",
            }
        )
