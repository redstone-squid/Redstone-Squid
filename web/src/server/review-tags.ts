import { loadEveryPage } from "@/api-client/pagination";
import { communityTagUses, tagProposalsList } from "@/generated/sdk.gen";
import type { ReviewedNameView, TagSummary } from "@/generated/types.gen";
import { reviewRoute } from "@/navigation/review";
import { load } from "./api";
import { allTags } from "./tags";

type Context = Parameters<typeof allTags>[0];

/** The kinds of name the tag queue reviews. */
export const TAG_KINDS = [
  "restriction",
  "pattern",
  "showcase",
] as const satisfies ReviewedNameView["kind"][];

/** Approved tags each kind of name can map to; restrictions and patterns take official ones. */
export async function loadTagChoices(context: Context) {
  const entries = await Promise.all(
    TAG_KINDS.map(async (kind) => {
      const tags = await allTags(context, {
        kind,
        sort: "display",
        ...(kind === "showcase" ? {} : { authority: "official" as const }),
      });
      return [
        kind,
        tags
          .filter((tag) => kind !== "showcase" || tag.value_type === "none")
          .map(({ key, name, aliases }) => ({ key, name, aliases })),
      ] as const;
    }),
  );
  return Object.fromEntries(entries) as Record<
    ReviewedNameView["kind"],
    Pick<TagSummary, "key" | "name" | "aliases">[]
  >;
}

/**
 * Every community tag, with tag `id` and a batch of the builds using it, for editing the tag
 * or moving its builds to others.
 */
export async function loadTagManagement(
  { locals: { api: client }, url }: Pick<Context, "locals" | "url">,
  headers: { Cookie: string },
  id: number,
) {
  const navigation = reviewRoute.at(url);
  async function definitions(status: "approved" | "archived") {
    const tags = await loadEveryPage((cursor) =>
      tagProposalsList({ client, headers, query: { status, cursor, page_size: 50 } }),
    );
    return tags.filter((item) => item.value_type === "none");
  }
  const [active, archived] = await Promise.all([definitions("approved"), definitions("archived")]);
  const tags = [...active, ...archived];
  const current = tags.find((tag) => tag.id === id);
  const uses = current
    ? await load(communityTagUses({ client, headers, path: { tag_id: id } }))
    : [];
  const size = 25;
  const batch = Math.max(
    0,
    Math.min(reviewRoute.read(url).batch ?? 0, Math.ceil(uses.length / size) - 1),
  );
  return {
    tags,
    current,
    uses: uses.slice(batch * size, (batch + 1) * size),
    total: uses.length,
    previous: batch > 0 ? navigation.update({ batch: batch - 1, done: null }) : null,
    next:
      (batch + 1) * size < uses.length ? navigation.update({ batch: batch + 1, done: null }) : null,
  };
}
