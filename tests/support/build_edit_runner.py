"""Small in-memory build editor for transport tests; database tests exercise the handler."""

from typing import override
from unittest.mock import AsyncMock

from squid.bot.submission.ui.build_edit import BuildEditWorkspace
from squid.core.actors import Actor, UserActor
from squid.core.builds.application.edit_values import BuildState
from squid.core.builds.application.tags import BuildTagResolver, replace_showcase_tags
from squid.core.builds.form import ChoiceOption, build_edit_manifest
from squid.core.builds.models import Build, Door
from squid.core.edits.application import EditRunner
from squid.core.edits.domain import (
    EditCommand,
    EditOutcome,
    EditReceipt,
    EditResult,
    Revision,
    require_revision,
)
from tests.support.acting import ActorBound
from tests.support.tags import official_tag


async def build_edit_actor() -> Actor:
    return UserActor(account_id=1)


class BuildEditRecorder(ActorBound, EditRunner):
    def __init__(self, build: Build | None = None, *, error: Exception | None = None) -> None:
        self.build = build or Door(id=1)
        self.error = error
        self.commands: list[EditCommand] = []

    @override
    async def execute(self, command: EditCommand) -> EditResult:
        actor = self.acting_actor()
        self.commands.append(command)
        if self.error is not None:
            raise self.error
        expected = command.expected[0]
        require_revision(expected, self.build.revision)
        state = BuildState.of(self.build)
        before = state.values()
        changes = command.values.unpack()
        changes.pop("comment", None)
        edited = state.edited(changes)
        if edited.showcase_tags != state.showcase_tags:
            resolver = AsyncMock(spec=BuildTagResolver)
            resolver.showcase_definitions.return_value = [
                official_tag(option.label, "showcase") for option in EDIT_OPTIONS["approved_showcase_tags"]
            ]
            await replace_showcase_tags(self.build, edited.showcase_tags, resolver)
        self.build.apply_spec(edited.spec)
        self.build.ai_generated = not edited.verified
        after = BuildState.of(self.build).values()
        if before != after:
            self.build.revision += 1
        revisions = (Revision(expected.target, self.build.revision),)
        receipt = EditReceipt(command, before, after, revisions)
        return EditResult(
            EditOutcome(
                command.operation_id, actor.key, command.fingerprint, revisions, changed=before != after, final=False
            ),
            receipt,
        )


EDIT_OPTIONS: dict[str, tuple[ChoiceOption, ...]] = {
    "approved_restrictions": (ChoiceOption("observerless", "Observerless"), ChoiceOption("seamless", "Seamless")),
    "approved_patterns": (ChoiceOption("regular", "Regular"), ChoiceOption("full_lamp", "Full Lamp")),
    "approved_showcase_tags": (ChoiceOption("compact", "Compact"),),
    "approved_source_versions": (ChoiceOption("Java 1.20", "Java 1.20"), ChoiceOption("Java 1.21", "Java 1.21")),
}
"""Small catalogues for saved-build editors in tests."""


async def _no_more_options(source: str) -> tuple[ChoiceOption, ...]:
    raise AssertionError(f"the test did not expect {source} to be loaded")


def edit_workspace(build: Build, *, showcase_only: bool = False) -> BuildEditWorkspace:
    """A saved-build workspace over the checked-in edit form and `EDIT_OPTIONS`."""
    return BuildEditWorkspace(
        build,
        build_edit_manifest(),
        EDIT_OPTIONS,
        load_options=_no_more_options,
        showcase_only=showcase_only,
        is_moderator=not showcase_only,
    )
