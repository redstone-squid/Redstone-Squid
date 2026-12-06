"""Retained candidate conversion preserves identity, missing values, and user corrections."""

from dataclasses import replace
from typing import Any, cast
from uuid import uuid4

import pytest
from whenever import Instant

from squid.core.actors import ActingContext, UserActor
from squid.core.builds.domain import BuildCategory, BuildSpec, DoorSpec
from squid.core.builds.form import SubmissionOrigin, build_submission_manifest
from squid.core.errors import ValidationError
from squid.core.messages.domain import MessageSnapshot
from squid.core.submissions.application.drafts import StoredDraft, SubmissionDraftService
from squid.core.submissions.application.forms import FormOptionSet, SubmissionFormService
from squid.core.submissions.application.inference_runs import InferenceCandidate
from squid.core.submissions.application.inferred_drafts import materialize_candidate
from squid.core.submissions.domain import DraftChange, DraftSnapshot
from tests.support.expansion import expansion_document


class Drafts:
    """Keep one draft and apply real snapshot changes, ignoring authorization and identifier lookup."""

    current: StoredDraft | None = None
    changes: int = 0

    async def create(self, **kwargs: Any) -> StoredDraft:
        if self.current is None:
            now = Instant.now()
            self.current = StoredDraft(
                DraftSnapshot(
                    kwargs["draft_id"], kwargs["owner_account_id"], "build_submission.v1", 1, kwargs["category"]
                ),
                SubmissionOrigin.DISCORD,
                now,
                now,
                now.add(days=7, days_assumed_24h_ok=True),
                inferred=kwargs["inferred"],
                door_expansion=kwargs.get("door_expansion"),
                source_messages=kwargs["source_messages"],
            )
        return self.current

    async def apply_change(self, identifier: object, change: DraftChange, **kwargs: Any) -> None:
        assert self.current is not None
        self.current = replace(self.current, snapshot=self.current.snapshot.apply(change))
        self.changes += 1

    async def get_accessible(self, identifier: object, *, context: ActingContext) -> StoredDraft:
        with context.scope():
            assert self.current is not None
            return self.current


class Forms:
    async def manifest(self, *, locale: str | None, context: ActingContext) -> object:
        return build_submission_manifest()

    async def options(self, source: str, category: str, *, locale: str | None, context: ActingContext) -> FormOptionSet:
        return FormOptionSet(source, category, revision=1, options=())


async def test_materialization_reuses_identity_without_overwriting_corrections() -> None:
    drafts = Drafts()
    source = MessageSnapshot(123)
    candidate = InferenceCandidate(
        uuid4(),
        uuid4(),
        7,
        BuildSpec(category=BuildCategory.DOOR, details=DoorSpec(door_dimensions=(3, None, None))),
        (source,),
    )
    first = await materialize_candidate(
        candidate,
        cast(SubmissionDraftService, drafts),
        cast(SubmissionFormService, Forms()),
        actor=UserActor(account_id=7),
    )
    assert first.snapshot.id == candidate.id
    assert first.source_messages == (source,)
    assert first.inferred
    assert first.snapshot.answers["opening_width"] == 3
    assert "opening_height" not in first.snapshot.answers
    assert "source_version" not in first.snapshot.answers
    replay = await materialize_candidate(
        candidate,
        cast(SubmissionDraftService, drafts),
        cast(SubmissionFormService, Forms()),
        actor=UserActor(account_id=7),
    )
    assert replay == first
    assert drafts.changes == 1


async def test_unknown_category_requires_explicit_selection() -> None:
    drafts = Drafts()
    candidate = InferenceCandidate(uuid4(), uuid4(), 7, BuildSpec(), ())
    with pytest.raises(ValidationError):
        await materialize_candidate(
            candidate,
            cast(SubmissionDraftService, drafts),
            cast(SubmissionFormService, Forms()),
            actor=UserActor(account_id=7),
        )
    assert drafts.current is None
    result = await materialize_candidate(
        candidate,
        cast(SubmissionDraftService, drafts),
        cast(SubmissionFormService, Forms()),
        actor=UserActor(account_id=7),
        category=BuildCategory.EXTENDER,
    )
    assert result.snapshot.category == "extender"
    assert candidate.spec.category is None


async def test_expansion_survives_materialization_outside_the_form_answers() -> None:
    document = expansion_document()
    candidate = InferenceCandidate(
        uuid4(), uuid4(), 7, BuildSpec(category=BuildCategory.DOOR, details=DoorSpec(parameterization=document)), ()
    )
    stored = await materialize_candidate(
        candidate,
        cast(SubmissionDraftService, Drafts()),
        cast(SubmissionFormService, Forms()),
        actor=UserActor(account_id=7),
    )
    assert stored.door_expansion == document
    assert "door_expansion" not in stored.snapshot.answers
