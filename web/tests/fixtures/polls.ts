import type { NetworkPollsListResponse, VoteSessionDetail } from "@/generated/types.gen";
import { pollScenarios } from "@/workbench/poll-fixtures";

const { open, closed } = pollScenarios();
const ballots = new Map<string, string>();

/** Network polls: one open, whose ballots last until the server stops, and one closed. */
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
    if (request.method === "DELETE") ballots.delete(signedIn);
    else ballots.set(signedIn, ((await request.json()) as { option_id: string }).option_id);
  }
  const option = signedIn === null ? undefined : ballots.get(signedIn);
  const polls: VoteSessionDetail[] = [
    { ...open, own_selection: option === undefined ? null : { option_id: option } },
    closed,
  ];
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
