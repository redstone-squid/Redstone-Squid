import type { NetworkPollsListResponse, VoteSessionDetail } from "@/generated/types.gen";
import { pollScenarios } from "@/workbench/poll-fixtures";

const { open, several, closed } = pollScenarios();
// Keyed by poll and visitor.
const ballots = new Map<string, string[]>();

/** Network polls: two open, whose ballots last until the server stops, and one closed. */
export async function routePolls(
  request: Request,
  url: URL,
  signedIn: string | null,
  problem: (request: Request, status: number, code: string) => Response,
): Promise<Response | undefined> {
  const [, segment, own] = /^\/v1\/vote-sessions\/(polls|\d+)(\/votes)?$/.exec(url.pathname) ?? [];
  if (segment === undefined) return undefined;
  if (own !== undefined) {
    if (signedIn === null) return problem(request, 401, "AUTHENTICATION_REQUIRED");
    if (request.method === "DELETE") ballots.delete(`${segment}:${signedIn}`);
    else {
      const { option_ids } = (await request.json()) as { option_ids: string[] };
      ballots.set(`${segment}:${signedIn}`, option_ids);
    }
  }
  const voted = (poll: VoteSessionDetail): VoteSessionDetail => {
    const options = signedIn === null ? undefined : ballots.get(`${poll.id}:${signedIn}`);
    return { ...poll, own_selection: options === undefined ? null : { option_ids: options } };
  };
  const polls: VoteSessionDetail[] = [voted(open), voted(several), closed];
  if (segment === "polls") {
    const statuses = url.searchParams.getAll("status");
    const items = polls.filter(({ status }) => statuses.includes(status));
    return Response.json({
      items,
      total: items.length,
      prev: null,
      next: null,
    } satisfies NetworkPollsListResponse);
  }
  const poll = polls.find(({ id }) => id === Number(segment));
  return poll === undefined ? problem(request, 404, "NOT_FOUND") : Response.json(poll);
}
