import type { VoteSessionDetail, VoteStatus } from "@/generated/types.gen";
import * as m from "@/locales/messages.gen";

/** A vote session that is a poll, which the API's shared type leaves open. */
export type Poll = VoteSessionDetail & { poll: NonNullable<VoteSessionDetail["poll"]> };

export const isPoll = (session: VoteSessionDetail): session is Poll => session.poll !== null;

/** Where a poll stands: when it closes or closed, or what is holding its result up. */
export function pollStatus({ status, poll }: Poll): string {
  const labels: Record<VoteStatus, () => string> = {
    open: () => m.pollCloses({ date: new Date(poll.deadline) }),
    counting: m.pollCounting,
    review: m.pollInReview,
    void: m.pollVoid,
    closed: () => m.pollClosed({ date: new Date(poll.voting_ended_at ?? poll.deadline) }),
  };
  return labels[status]();
}

/** How many people voted, said so when their votes for each option can add up to more. */
export function pollTurnout({ poll, tallies }: Poll): string {
  const count = tallies?.ballots ?? 0;
  return poll.multiple_choice ? m.pollTurnoutSeveral({ count }) : m.pollTurnout({ count });
}

/** Each option's votes, in the poll's order, or null while the poll keeps its results hidden. */
export function pollResults({ options, tallies, poll, voters, own_selection }: Poll) {
  if (tallies === null) return null;
  const winners = poll.winning_option_ids ?? [];
  // With several places to win, everything tied for the last one wins too.
  const tied = poll.winner_count === 1 && winners.length > 1;
  return options.map(({ id, label }) => {
    const votes = tallies.raw[id] ?? 0;
    const won = winners.includes(id);
    return {
      id,
      label: label ?? id,
      notes: [
        ...(won ? [tied ? m.pollTied() : m.pollWinner()] : []),
        ...(own_selection?.option_ids.includes(id) ? [m.pollOwnOption()] : []),
      ],
      votes,
      share: tallies.ballots === 0 ? 0 : votes / tallies.ballots,
      won,
      // Hidden profiles count as votes but stay unnamed.
      voters: (voters ?? []).flatMap((voter) =>
        voter.option_id === id && voter.name !== null ? [voter.name] : [],
      ),
    };
  });
}
