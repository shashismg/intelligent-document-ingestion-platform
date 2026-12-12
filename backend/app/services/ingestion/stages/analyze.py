"""Measure the document and choose its chunking policy."""

from app.models.enums import ProcessingStatus
from app.services.analysis import analyze
from app.services.chunking.selector import PolicySelector
from app.services.ingestion.pipeline import PipelineContext, StageResult


class AnalyzeStage:
    status = ProcessingStatus.ANALYZING

    def __init__(self, selector: PolicySelector) -> None:
        self.selector = selector

    def run(self, ctx: PipelineContext) -> StageResult:
        if ctx.document is None:
            raise RuntimeError("extraction must run before analysis")
        decision = self.selector.select(analyze(ctx.document))
        ctx.policy = decision.policy
        return StageResult(
            metrics={"policy": decision.policy.value, "rule": decision.rule},
            document_fields={
                "chunking_strategy": decision.policy.value,
                "chunking_policy_version": decision.policy_version,
                "chunking_decision": decision.model_dump(mode="json", exclude_none=True),
            },
        )

    def compensate(self, ctx: PipelineContext) -> None:
        return None
