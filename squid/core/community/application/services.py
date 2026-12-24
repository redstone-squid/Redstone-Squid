"""Community automation application services."""

import re

from squid.core.community.domain import RedstonerDecision, RedstonerDecisionKind, RedstonerPolicy


class RedstonerService:
    """Decide whether a starboard post should grant the redstoner role."""

    _message_link_pattern = re.compile(r"https://discord\.com/channels/\d+/\d+/\d+")

    def __init__(self, policy: RedstonerPolicy):
        self._policy = policy

    def evaluate(
        self,
        *,
        author_id: int,
        channel_id: int,
        mentioned_user_ids: list[int],
        content: str,
    ) -> RedstonerDecision:
        """Check the configured sender and channel, then require one mention and a message link.

        A matching post produces a grant decision; the caller assigns the role.
        This method checks the link's syntax without fetching its target.
        """
        if author_id != self._policy.starboard_author_id or channel_id != self._policy.starboard_channel_id:
            return RedstonerDecision(RedstonerDecisionKind.IGNORE)

        if len(mentioned_user_ids) != 1:
            return RedstonerDecision(
                RedstonerDecisionKind.MALFORMED,
                reason=f"Expected 1 mention from starboard, got {len(mentioned_user_ids)}",
            )

        match = self._message_link_pattern.search(content)
        if match is None:
            return RedstonerDecision(
                RedstonerDecisionKind.MALFORMED,
                reason="Starboard post does not contain a Discord message link",
            )

        return RedstonerDecision(
            RedstonerDecisionKind.GRANT,
            member_id=mentioned_user_ids[0],
            source_message_url=match.group(0),
        )
