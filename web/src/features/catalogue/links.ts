import { type ScopedRecordLink, scopeOf } from "@/features/catalogue/records/presentation";
import type { RecordScope } from "@/features/catalogue/records/records-route";
import type { MetadataSearchEntry, PublicBuildCreator, TagLink } from "@/generated/types.gen";
import { formatListParts } from "@/locales/format";
import { creatorRoute, creditedNameRoute } from "@/navigation/accounts";
import { officialTagRoute, tagRoute } from "@/navigation/tags";
import { hoverCard } from "@/ui/overlays/hover-card";

/** The builds credited under a name, whoever owns them. */
export const creditedNameHref = (name: string): string => creditedNameRoute({ name }).href();

export function metadataHref(hit: MetadataSearchEntry): string | undefined {
  if (hit.slug != null) return tagRoute({ slug: hit.slug }).href();
  return hit.metadata_kind === "creator" ? creditedNameHref(hit.title) : undefined;
}

export type LinkPreviewKind = "build" | "record" | "tag" | "creator" | "name";

/**
 * The hover card a reference to a build, record, tag or creator shows, for a link's
 * `hoverCard`. A link that is the item itself, such as a card or row, shows none.
 */
export const linkPreview = {
  build: (id: number) => hoverCard("build", id),
  record: (record: ScopedRecordLink, recordScope?: RecordScope) =>
    hoverCard("record", `${String(record.record_id)}:${scopeOf(record, recordScope).scope}`),
  tag: (tag: { slug: string }) => hoverCard("tag", tag.slug),
  creator: (creator: Pick<PublicBuildCreator, "name" | "account_id">) =>
    creator.account_id == null
      ? hoverCard("name", creator.name)
      : hoverCard("creator", creator.account_id),
};

/** A tag chip's link and hover card; only pattern and restriction tags have a page. */
export const officialTagLink = (tag: { kind: string; slug: string }) => ({
  href: officialTagRoute(tag)?.href(),
  hoverCard: linkPreview.tag(tag),
});

/** Tag names as list parts, each linked to the tag among `links` that has its name. */
export function tagListParts(names: string[], links: readonly TagLink[] = []) {
  return formatListParts(names).map(({ type, value }) => {
    const tag = type === "element" ? links.find((link) => link.name === value) : undefined;
    return { text: value, ...(tag && officialTagLink(tag)) };
  });
}

/** The owner's page once someone owns the credit, otherwise the credited name's. */
export const creatorHref = (creator: Pick<PublicBuildCreator, "name" | "account_id">): string =>
  creator.account_id == null
    ? creditedNameHref(creator.name)
    : creatorRoute({ id: creator.account_id }).href();
