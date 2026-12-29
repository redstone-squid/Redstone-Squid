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

/** Each option's votes, in the poll's order, or null while the poll keeps its results hidden. */
export function pollResults({ options, tallies, status, voters, own_selection }: Poll) {
  if (tallies === null) return null;
  const most = Math.max(...Object.values(tallies.raw), 0);
  const tied = Object.values(tallies.raw).filter((votes) => votes === most).length > 1;
  return options.map(({ id, label }) => {
    const votes = tallies.raw[id] ?? 0;
    const won = status === "closed" && votes > 0 && votes === most;
    return {
      id,
      label: label ?? id,
      notes: [
        ...(won ? [tied ? m.pollTied() : m.pollWinner()] : []),
        ...(own_selection?.option_id === id ? [m.pollOwnOption()] : []),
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
