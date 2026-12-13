import type {
  InsertEntry,
  CollectionMemberships,
  CollectionCreate,
  CollectionDetail,
  CollectionItem,
  CollectionPerson,
  CollectionSettings,
  CollectionSummary,
  PublicBuildSummary,
} from "@/generated/types.gen";

/**
 * Collections for the fixture API. Each belongs to the browser session that made it, so tests
 * stay apart, while anyone may read one that isn't private. Writes check `If-Match` against
 * the revision as the API does. Entries resolve builds from the fixture catalogue; other kinds
 * resolve to nothing, as if they had stopped being public.
 */
type Stored = Omit<CollectionDetail, "entries" | "entry_id" | "owned"> & {
  session: string;
  entries: Pick<CollectionItem, "id" | "note" | "target">[];
};
const collections = new Map<string, Stored>();

const json = (body: unknown, status = 200, headers: Record<string, string> = {}) =>
  Response.json(body, { status, headers: { "Cache-Control": "no-store", ...headers } });
const etag = (stored: Stored) => `"collection-${stored.id}-r${stored.revision}"`;

type Problem = (request: Request, status: number, code: string) => Response;

/**
 * Answer a collection request, or return undefined for other paths. `session` names the
 * signed-in browser and `owner` the account it is signed in as.
 */
export async function routeCollections(
  request: Request,
  url: URL,
  session: string | null,
  owner: CollectionPerson | null,
  builds: PublicBuildSummary[],
  problem: Problem,
): Promise<Response | undefined> {
  const path = url.pathname;
  const publicList = /^\/v1\/accounts\/([^/]+)\/collections$/.exec(path);
  if (!path.startsWith("/v1/collections") && publicList === null) return undefined;

  const card = (entry: Stored["entries"][number]) =>
    entry.target?.kind === "build"
      ? (builds.find((build) => build.id === entry.target?.id) ?? null)
      : null;
  const resolved = (stored: Stored, owned: boolean) =>
    stored.entries
      .map((entry) => {
        const found = card(entry);
        return { ...entry, target: found === null ? null : entry.target, card: found };
      })
      .filter((entry) => owned || entry.target !== null);
  const summary = (stored: Stored, entryId: string | null = null): CollectionSummary => ({
    ...stored,
    entry_count: resolved(stored, stored.session === session).length,
    thumbnails: resolved(stored, false).flatMap((entry) =>
      entry.card?.preview ? [entry.card.preview] : [],
    ),
    entry_id: entryId,
  });
  const detail = (stored: Stored, status = 200) =>
    json(
      {
        ...summary(stored),
        entries: resolved(stored, stored.session === session),
        owned: stored.session === session,
      } satisfies CollectionDetail,
      status,
      { ETag: etag(stored) },
    );
  const page = (items: CollectionSummary[]) =>
    json({ items, total: items.length, next: null, prev: null });

  if (publicList !== null)
    return page(
      collections
        .values()
        .filter((stored) => stored.owner?.id === publicList[1] && stored.visibility === "public")
        .map((stored) => summary(stored))
        .toArray(),
    );

  if (path === "/v1/collections" && request.method === "GET") {
    if (session === null) return problem(request, 401, "AUTHENTICATION_REQUIRED");
    const kind = ["build", "record", "creator", "tag"].find((name) =>
      url.searchParams.has(`${name}_id`),
    );
    const id = kind === undefined ? null : url.searchParams.get(`${kind}_id`);
    return page(
      collections
        .values()
        .filter((stored) => stored.session === session)
        .toArray()
        .toSorted((a, b) => b.updated_at.localeCompare(a.updated_at))
        .map((stored) =>
          summary(
            stored,
            stored.entries.find(
              (entry) => entry.target?.kind === kind && String(entry.target?.id) === id,
            )?.id ?? null,
          ),
        ),
    );
  }
  let create: CollectionCreate | undefined;
  if (path === "/v1/collections/memberships") {
    const body = (await request.json()) as CollectionMemberships;
    for (const change of body.changes) {
      const stored = collections.get(change.collection_id);
      if (stored?.session !== session) return problem(request, 404, "NOT_FOUND");
      if (stored.revision !== change.revision) return problem(request, 412, "REVISION_CONFLICT");
      if (change.remove_entry_id != null)
        stored.entries = stored.entries.filter((entry) => entry.id !== change.remove_entry_id);
      else stored.entries.push({ id: crypto.randomUUID(), note: null, target: body.target });
      stored.revision += 1;
    }
    if (body.new_title == null) return new Response(null, { status: 204 });
    create = { title: body.new_title, first_entry: { target: body.target } };
  }
  if (create || (path === "/v1/collections" && request.method === "POST")) {
    if (session === null) return problem(request, 401, "AUTHENTICATION_REQUIRED");
    const body = create ?? ((await request.json()) as CollectionCreate);
    const stored: Stored = {
      id: crypto.randomUUID(),
      session,
      owner,
      title: body.title,
      description: body.description ?? null,
      visibility: body.visibility ?? "private",
      revision: 1,
      updated_at: new Date().toISOString(),
      entry_count: 0,
      thumbnails: [],
      entries: body.first_entry
        ? [{ id: crypto.randomUUID(), note: body.first_entry.note ?? null, ...body.first_entry }]
        : [],
    };
    collections.set(stored.id, stored);
    if (create) return new Response(null, { status: 204 });
    return json(summary(stored), 201, { ETag: etag(stored) });
  }

  const [, id, , entryId, part] =
    /^\/v1\/collections\/([^/]+)(\/entries(?:\/([^/]+)(?:\/(note|position))?)?)?$/.exec(path) ?? [];
  const stored = id === undefined ? undefined : collections.get(id);
  if (stored === undefined || (stored.visibility === "private" && stored.session !== session))
    return problem(request, 404, "NOT_FOUND");
  if (request.method === "GET") return detail(stored);
  if (stored.session !== session) return problem(request, 404, "NOT_FOUND");
  const expected = request.headers.get("If-Match");
  if (expected !== null && expected !== "" && expected !== etag(stored))
    return problem(request, 412, "REVISION_CONFLICT");

  const index = stored.entries.findIndex((entry) => entry.id === entryId);
  const entry = stored.entries[index];
  if (request.method === "DELETE" && entryId === undefined) {
    collections.delete(stored.id);
    return new Response(null, { status: 204 });
  }
  if (request.method === "PUT" && entryId === undefined) {
    const body = (await request.json()) as CollectionSettings;
    Object.assign(stored, {
      title: body.title,
      description: body.description ?? null,
      visibility: body.visibility ?? "private",
    });
  } else if (request.method === "POST" && entryId === undefined) {
    const body = (await request.json()) as InsertEntry;
    const at = stored.entries.findIndex((entry) => entry.id === body.before_entry_id);
    stored.entries.splice(at < 0 ? stored.entries.length : at, 0, {
      id: crypto.randomUUID(),
      note: body.note ?? null,
      target: body.target,
    });
  } else if (entry === undefined) {
    return problem(request, 404, "NOT_FOUND");
  } else if (request.method === "DELETE") {
    stored.entries.splice(index, 1);
  } else if (part === "note") {
    entry.note = ((await request.json()) as { note: string | null }).note;
  } else if (part === "position") {
    const before = ((await request.json()) as { before_entry_id: string | null }).before_entry_id;
    stored.entries.splice(index, 1);
    const at = stored.entries.findIndex((other) => other.id === before);
    stored.entries.splice(at === -1 ? stored.entries.length : at, 0, entry);
  } else {
    return problem(request, 404, "NOT_FOUND");
  }
  stored.revision += 1;
  stored.updated_at = new Date().toISOString();
  return detail(stored);
}
