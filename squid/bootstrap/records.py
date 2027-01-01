"""Assemble record services for one invocation."""

from dataclasses import dataclass
from functools import cached_property
from typing import TYPE_CHECKING

from squid.core.records.application import RecordAdministrationService, RecordComputationService, RecordService
from squid.core.records.application.preview import RecordPreviews

if TYPE_CHECKING:
    from squid.bootstrap import Services


@dataclass(frozen=True)
class RecordServices:
    scope: Services

    @cached_property
    def computation(self) -> RecordComputationService:
        return RecordComputationService(
            uow_factory=self.scope.uow_factory,
            compute_limiter=self.scope.infra.record_compute_limiter,
            span_analyses=self.scope.infra.span_analyses,
            attempts=lambda attempt: self.scope.infra.open(attempt).records.computation,
            actor=self.scope.context.effective,
        )

    @cached_property
    def previews(self) -> RecordPreviews:
        return RecordPreviews(
            self.computation,
            self.scope.submissions.drafts,
            self.scope.viewer_queries,
            uow_factory=self.scope.uow_factory,
            candidates=self.scope.infra.preview_candidates,
        )

    @cached_property
    def results(self) -> RecordService:
        return RecordService(
            self.computation,
            permissions=self.scope.permissions,
            uow_factory=self.scope.uow_factory,
            actor=self.scope.context.effective,
        )

    @cached_property
    def administration(self) -> RecordAdministrationService:
        return RecordAdministrationService(
            self.computation,
            self.scope.permissions,
            uow_factory=self.scope.uow_factory,
            actor=self.scope.context.effective,
        )
