"""Private review of persisted recalculation candidates."""

from typing import TYPE_CHECKING, Any, Self, override
from uuid import UUID

import squid_ui as sl
import squid_ui.ext.discord as sd
from squid.bot.ui import tr
from squid.core.errors import SquidError
from squid.core.submissions.application.recalculation_values import RecalculationProposal
from squid_i18n import md_tr
from squid_ui.ext.discord.target_types import ComponentsV2Target

if TYPE_CHECKING:
    from squid.bot.app import RedstoneSquid


class RecalculationProposalScreen(sd.Screen[None, Any, "RedstoneSquid"]):
    """Review inferred corrections against an existing build before applying them.

    Choosing a target records the build revision shown in the diff. Approval may
    apply only against that revision; Renew review loads a new diff if the build
    changed, so a correction cannot silently overwrite an intervening edit.
    """

    policy = sd.ResponseSpec(audience="personal", timeout=600)
    proposal: RecalculationProposal = sl.state()
    notice: sl.TextLike = sl.state("")

    def __init__(self, proposal: RecalculationProposal, targets: tuple[int, ...]) -> None:
        self.proposal = proposal
        self.targets = targets

    @classmethod
    async def load(cls, proposal_id: UUID, request: sd.Request[Any, RedstoneSquid]) -> Self:
        """Reload retained review state and current target choices after restart."""
        actor = await request.client.actors.resolve(request)
        proposal = await request.client.application_for(actor).submission_recalculations.get(proposal_id)
        builds = request.client.current_application().builds
        targets = tuple(await builds.list_ids_for_source_message(proposal.source_message_id))
        return cls(proposal, targets)

    @override
    def render(self) -> sl.DocumentLike[ComponentsV2Target, sd.Request[Any, RedstoneSquid]]:
        proposal = self.proposal
        if proposal.applied_revision is not None:
            build_id, revision = proposal.build_id, proposal.applied_revision
            return (sl.status(md_tr(t"recalculation-applied = Applied to build #{build_id}, revision {revision}.")),)
        changes = [
            f"{name.replace('_', ' ')}: {proposal.before.get(name)!s} → {value!s}"
            for name, value in proposal.after.items()
            if proposal.before.get(name) != value
        ]
        nodes: list[sl.LayoutNode[ComponentsV2Target, sd.Request[Any, RedstoneSquid]]] = [
            sl.heading(tr(t"recalculation-heading = Review recalculation")),
        ]
        if self.notice:
            nodes.append(sl.status(self.notice))
        if changes:
            nodes.append(sl.paginated(*(sl.paragraph(change) for change in changes), key="changes"))
        elif proposal.build_id is not None:
            nodes.append(sl.note(tr(t"bot-submission-ui-views-no-changes-to-review-yet = No changes to review yet.")))
        if proposal.build_id is None:
            if self.targets:
                nodes.append(
                    sl.paragraph(tr(t"recalculation-choose-target = Choose a target build to review the changes."))
                )
                menus = [
                    sl.choices(
                        *(
                            sl.choice(md_tr(t"recalculation-target = Build #{target}"), key=str(target))
                            for target in self.targets[start : start + 25]
                        ),
                        key=f"target-{start}",
                        on_change=self._match,
                    ).unbreakable()
                    for start in range(0, len(self.targets), 25)
                ]
                nodes.append(sl.paginated(*menus, key="targets", title=""))
            else:
                nodes.append(sl.note(tr(t"recalculation-no-target = No existing build is linked to this message.")))
        else:
            build_id, revision = proposal.build_id, proposal.expected_revision
            nodes.append(sl.note(md_tr(t"recalculation-reviewed = Build #{build_id}, reviewed revision {revision}.")))
            nodes.append(
                sl.actions(
                    sl.action(tr(t"recalculation-approve = Approve changes"), self._approve, key="approve"),
                    sl.action(tr(t"recalculation-renew = Renew review"), self._renew, key="renew"),
                    key="review",
                    overflow="menu",
                )
            )
        return nodes

    async def _match(self, event: sd.ChoiceEvent[RedstoneSquid]) -> None:
        actor = await event.context.client.actors.resolve(event.context)
        try:
            self.proposal = await event.context.client.application_for(actor).submission_recalculations.match(
                self.proposal.id, int(event.selected[0])
            )
            self.notice = ""
        except SquidError as error:
            self.notice = error.public_text()

    async def _approve(self, event: sd.PressEvent[RedstoneSquid]) -> None:
        await event.acknowledge()
        actor = await event.context.client.actors.resolve(event.context)
        try:
            self.proposal = await event.context.client.application_for(actor).submission_recalculations.approve(
                self.proposal.id
            )
        except SquidError as error:
            self.notice = error.public_text()

    async def _renew(self, event: sd.PressEvent[RedstoneSquid]) -> None:
        actor = await event.context.client.actors.resolve(event.context)
        if self.proposal.build_id is not None:
            self.proposal = await event.context.client.application_for(actor).submission_recalculations.match(
                self.proposal.id, self.proposal.build_id, renew=True
            )
            self.notice = tr(t"recalculation-renewed = Review the refreshed diff before approving.")
