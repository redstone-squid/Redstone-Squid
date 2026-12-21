"""Build inference application tests."""

from collections.abc import Sequence
from dataclasses import replace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from pydantic import BaseModel

from squid.core.builds.application import (
    BuildInferenceInput,
    BuildInferenceService,
    ContextIdentity,
    ContextMessage,
    InferenceResult,
    InferredBuild,
    InlineImage,
)
from squid.core.builds.domain import DoorSpec, RestrictionTypeLiteral
from squid.core.builds.domain.credits import CreditKind, CreditRole, ProviderIdentity, read_creditee
from squid.core.builds.form import SubmissionOrigin, build_submission_manifest
from squid.core.submissions.application.prefill import project_submission
from squid.core.versions.errors import InvalidVersionError
from tests.support.expansion import expansion_document


def inferred(**overrides: Any) -> InferredBuild:
    values: dict[str, Any] = {
        "source_message_ids": [10],
        "build_category": "Piston Door",
        "component_restrictions": ["No Observers", "Mystery"],
        "wiring_placement_restrictions": ["Seamless"],
        "animated_restrictions": ["Symmetrical"],
        "miscellaneous_restrictions": [],
        "door_type": ["Regular", "Unknown Pattern"],
        "door_orientation": "Normal",
        "door_width": 3,
        "door_height": 4,
        "door_depth": 1,
        "build_width": 8,
        "build_height": 9,
        "build_depth": 10,
        "opening_time": {"value": "1.0s", "qualifier": None},
        "closing_time": {"value": "0.5s", "qualifier": None},
        "visible_opening_time": None,
        "visible_closing_time": None,
        "credits": [
            {"name": name, "kind": "name", "role": "creator", "source_message_id": 10}
            for name in ["BuilderOne", "BuilderTwo"]
        ],
        "version_spec": "1.20+",
        "author_notes": [],
        "confidence": "high",
    }
    values.update(overrides)
    return InferredBuild.model_validate(values)


class FakeTextGenerator:
    def __init__(self, output: InferenceResult | None) -> None:
        self.output = output
        self.calls: list[tuple[str, str, type[BaseModel], str, Sequence[InlineImage], str | None]] = []

    async def generate[T: BaseModel](
        self,
        system: str,
        user: str,
        schema: type[T],
        *,
        model: str,
        images: Sequence[InlineImage] = (),
        reasoning_effort: str | None = None,
    ) -> T | None:
        self.calls.append((system, user, schema, model, images, reasoning_effort))
        return self.output  # type: ignore[return-value]


class FakeTags:
    async def inference_vocabulary(self) -> str:
        return '{"component": ["No Observers"]}'

    async def validate_restrictions(
        self, restrictions: list[str], type: RestrictionTypeLiteral
    ) -> tuple[list[str], list[str]]:
        return [value for value in restrictions if value != "Mystery"], [
            value for value in restrictions if value == "Mystery"
        ]

    async def validate_door_types(self, door_types: list[str]) -> tuple[list[str], list[str]]:
        return [value for value in door_types if value == "Regular"], [
            value for value in door_types if value != "Regular"
        ]


class FakeVersions:
    def __init__(self) -> None:
        self.resolved_specs: list[str] = []

    async def resolve_spec(self, version_spec: str) -> list[str]:
        self.resolved_specs.append(version_spec)
        return ["Java 1.20.0", "Java 1.21.0"]


def source(*, images: tuple[InlineImage, ...] = ()) -> BuildInferenceInput:
    return BuildInferenceInput(
        primary=(
            ContextMessage(10, "Builder", 20, "A redstone door", "2026-01-01T00:00:00Z", "primary", "1 image"),
            ContextMessage(11, "Builder", 20, "and it is fast", "2026-01-01T00:00:05Z", "primary"),
        ),
        context=(ContextMessage(9, "Other", 21, "Earlier context", "2025-12-31T23:59:00Z", "preceding"),),
        images=images,
        channel_id=30,
        server_id=40,
    )


async def test_infer_maps_structured_build_and_validates_tags() -> None:
    generator = FakeTextGenerator(InferenceResult(builds=[inferred(source_message_ids=[11, 10])]))
    service = BuildInferenceService(generator, FakeTags(), FakeVersions(), "system prompt")

    builds = await service.infer(source(), model="test-model", reasoning_effort="low")

    assert len(builds) == 1
    build = builds[0]
    assert generator.calls[0][0] == 'system prompt\n\nAPPROVED TAGS\n{"component": ["No Observers"]}'
    assert '<message id="10" author="Builder"' in generator.calls[0][1]
    assert generator.calls[0][2:] == (InferenceResult, "test-model", (), "low")
    # Both primary messages are retained in submission order, each keeping its own
    # content: the bundle is a body message plus a follow-up, not one concatenation.
    assert [message.id for message in build.source_messages] == [10, 11]
    assert [message.content for message in build.source_messages] == ["A redstone door", "and it is fast"]
    assert build.spec.completion_time is None
    assert build.source_messages[0].channel_id == 30
    assert build.source_messages[0].guild_id == 40
    assert str(build.source_messages[0].created_at) == "2026-01-01T00:00:00Z"
    assert build.spec.category is not None
    assert build.spec.category.value == "Door"
    assert isinstance(build.spec.details, DoorSpec)
    assert build.spec.details.door_dimensions == (3, 4, 1)
    assert build.spec.dimensions == (8, 9, 10)
    assert build.spec.component_restrictions == ("No Observers",)
    assert build.spec.unresolved.restrictions == (("component_restrictions", "Mystery"),)
    assert build.spec.patterns == ("Regular",)
    assert build.spec.unresolved.patterns == ("Unknown Pattern",)
    assert build.spec.version_spec == "1.20+"
    assert build.spec.versions == ("Java 1.20.0", "Java 1.21.0")
    assert build.spec.description is None
    assert build.spec.details.normal_opening_time == 20
    assert build.spec.details.normal_closing_time == 10


async def test_infer_returns_multiple_or_no_builds() -> None:
    service = BuildInferenceService(
        FakeTextGenerator(InferenceResult(builds=[inferred(), inferred(source_message_ids=[11])])),
        FakeTags(),
        FakeVersions(),
        "prompt",
    )
    assert len(await service.infer(source(), model="model")) == 2

    empty_service = BuildInferenceService(
        FakeTextGenerator(InferenceResult(builds=[])), FakeTags(), FakeVersions(), "prompt"
    )
    assert await empty_service.infer(source(), model="model") == []


async def test_infer_passes_images_to_generator() -> None:
    image = InlineImage(b"image", "image/png", 10, "attachment")
    generator = FakeTextGenerator(InferenceResult(builds=[]))
    service = BuildInferenceService(generator, FakeTags(), FakeVersions(), "prompt")

    await service.infer(source(images=(image,)), model="model")

    assert generator.calls[0][4] == (image,)


@pytest.mark.parametrize("error", [ValueError("invalid number"), InvalidVersionError("invalid selection")])
async def test_invalid_version_preserves_candidates_for_review(
    error: Exception, monkeypatch: pytest.MonkeyPatch
) -> None:
    versions = FakeVersions()
    resolve = AsyncMock(side_effect=[error, ["Java 1.20.0"]])
    monkeypatch.setattr(versions, "resolve_spec", resolve)
    service = BuildInferenceService(
        FakeTextGenerator(InferenceResult(builds=[inferred(version_spec="Java unknown"), inferred()])),
        FakeTags(),
        versions,
        "prompt",
    )

    builds = await service.infer(source(), model="model")

    assert len(builds) == 2
    assert builds[0].spec.version_spec == "Java unknown"
    assert builds[0].spec.versions == ()
    assert builds[1].spec.versions == ("Java 1.20.0",)


async def test_unparseable_timings_preserve_source_facts_without_model_review_commentary() -> None:
    text = "opens in between 1 and 2 seconds"
    service = BuildInferenceService(
        FakeTextGenerator(
            InferenceResult(
                builds=[
                    inferred(
                        opening_time={"value": "between 1 and 2 seconds", "qualifier": None},
                        author_notes=[{"source_message_id": 10, "text": text}],
                        review_notes=["Unclear whether flush + funnel describes one build or two variants."],
                    )
                ]
            )
        ),
        FakeTags(),
        FakeVersions(),
        "prompt",
    )

    inputs = replace(source(), primary=(ContextMessage(10, "Builder", 20, text, "", "primary"),))
    (build,) = await service.infer(inputs, model="model")

    assert isinstance(build.spec.details, DoorSpec)
    assert build.spec.details.normal_opening_time is None
    assert build.spec.description == text
    assert build.review_notes == ("Unclear whether flush + funnel describes one build or two variants.",)
    prefill = project_submission(build.spec, build_submission_manifest(), {}, origin=SubmissionOrigin.DISCORD)
    assert prefill.answers["description"] == text


def test_explicit_names_and_contributions_do_not_become_minecraft_usernames() -> None:
    value = inferred(
        credits=[
            {"name": "Alice", "kind": "name", "role": "creator", "source_message_id": 10},
            {"name": "Bob", "kind": "name", "role": "layout", "source_message_id": 10},
        ]
    )
    credits = BuildInferenceService._credits(value, source().primary)
    assert [(credit.name, credit.kind, credit.role) for credit in credits] == [
        ("Alice", CreditKind.NAME, CreditRole.CREATOR),
        ("Bob", CreditKind.NAME, CreditRole.LAYOUT),
    ]


def test_only_observed_discord_ids_can_resolve_to_an_account() -> None:
    message = ContextMessage(
        10,
        "Poster",
        20,
        "By <@30> with help from Else",
        "",
        "primary",
        mentions=(ContextIdentity(30, "Alice", "alice_d"),),
    )
    value = inferred(
        credits=[
            {"name": "wrong snapshot", "kind": "discord", "subject": "30", "role": "creator", "source_message_id": 10},
            {"name": "Else", "kind": "discord", "subject": "999", "role": "contributor", "source_message_id": 10},
        ]
    )
    credits = BuildInferenceService._credits(value, [message])
    assert credits[0].who == ProviderIdentity(kind=CreditKind.DISCORD, name="Alice", username="alice_d", subject="30")
    assert credits[1].who == ProviderIdentity(kind=CreditKind.DISCORD, name="Else")


async def test_expandable_source_facts_survive_inference_without_sample_dimensions() -> None:
    document = expansion_document()
    text = "\n".join(
        ["A redstone door", document.raw_description or ""]
        + [
            value
            for branch in document.branches
            for value in (
                branch.opening_width,
                branch.opening_height,
                branch.opening_depth,
                branch.volume,
                branch.domain,
                branch.claimed_record_domain,
            )
            if value is not None
        ]
        + [timing.expression for branch in document.branches for timing in branch.timings]
    )
    inputs = source()
    inputs = replace(inputs, primary=(replace(inputs.primary[0], content=text),))
    generator = FakeTextGenerator(
        InferenceResult(
            builds=[
                inferred(
                    door_expansion=document,
                    door_width=None,
                    door_height=None,
                    door_depth=None,
                )
            ]
        )
    )
    service = BuildInferenceService(generator, FakeTags(), FakeVersions(), "system prompt")
    builds = await service.infer(inputs, model="test-model")
    assert isinstance(builds[0].spec.details, DoorSpec)
    actual = builds[0].spec.details.parameterization
    assert actual is not None
    assert actual.parameters == document.parameters
    assert actual.raw_description == document.raw_description
    assert [branch.model_dump(exclude={"evidence"}) for branch in actual.branches] == [
        branch.model_dump(exclude={"evidence"}) for branch in document.branches
    ]
    assert builds[0].spec.details.door_dimensions == (None, None, None)


@pytest.mark.parametrize(
    ("kind", "subject", "username"),
    [
        ("name", "20", "builder"),
        ("minecraft_java", "not-a-uuid", "builder"),
        ("minecraft_bedrock", "not-an-xuid", "builder"),
    ],
)
async def test_malformed_provider_fields_do_not_discard_a_build_or_its_other_credits(
    kind: str, subject: str, username: str
) -> None:
    message = ContextMessage(10, "Poster", 20, f"By Builder and Alice; reference {subject}", "", "primary")
    value = inferred(
        credits=[
            {
                "name": "Builder",
                "kind": kind,
                "role": "creator",
                "source_message_id": 10,
                "subject": subject,
                "username": username,
            },
            {"name": "Alice", "kind": "name", "role": "contributor", "source_message_id": 10},
        ]
    )
    service = BuildInferenceService(
        FakeTextGenerator(InferenceResult(builds=[value, inferred(source_message_ids=[11])])),
        FakeTags(),
        FakeVersions(),
        "system",
    )
    inputs = BuildInferenceInput((message, source().primary[1]), (), (), 30, 40)
    builds = await service.infer(inputs, model="test")

    assert len(builds) == 2
    assert [credit.name for credit in builds[0].spec.credits] == ["Builder", "Alice"]
    expected = read_creditee(CreditKind(kind), "Builder", username=None if kind == "name" else username)
    assert builds[0].spec.credits[0].who == expected


async def test_inference_keeps_valid_links_when_the_model_invents_an_empty_or_malformed_url() -> None:
    urls = ["", "javascript:alert(1)", "https://[invalid", "https://example.test/a b", "https://example.test/video.mp4"]
    message = ContextMessage(10, "Builder", 20, "References: " + " ".join(urls), "", "primary")
    value = inferred(links=[{"url": url, "media_type": "video"} for url in urls])
    service = BuildInferenceService(
        FakeTextGenerator(InferenceResult(builds=[value])), FakeTags(), FakeVersions(), "system"
    )
    [build] = await service.infer(BuildInferenceInput((message,), (), (), 30, 40), model="test")
    assert [link.url for link in build.spec.links] == [urls[-1]]
    assert build.spec.description is None
    prefill = project_submission(build.spec, build_submission_manifest(), {}, origin=SubmissionOrigin.DISCORD)
    assert prefill.unresolved == ()
    assert prefill.answers["links"] == [{"url": urls[-1], "kind": "video"}]
