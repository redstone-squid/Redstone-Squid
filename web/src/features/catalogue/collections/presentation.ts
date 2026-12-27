import * as m from "@/locales/messages.gen";
import type { CollectionSummary, CollectionVisibility } from "@/generated/types.gen";

const collectionVisibilityLabels = {
  private: m.collectionPrivate,
  unlisted: m.collectionUnlisted,
  public: m.collectionPublic,
} satisfies Record<CollectionVisibility, () => string>;
export const collectionVisibilityLabel = (visibility: CollectionVisibility): string =>
  collectionVisibilityLabels[visibility]();

export function collectionFacts(item: CollectionSummary): string {
  return `${m.collectionEntryCount({ count: item.entry_count })} · ${collectionVisibilityLabel(item.visibility)}`;
}

/** The same choices appear in the dialog and its form fallback. */
export function collectionChoices(items: CollectionSummary[], submit?: string) {
  return {
    type: "checkbox",
    name: "collection",
    label: m.collectionsTitle(),
    labelVisibility: "hidden",
    options: items.map((item) => ({
      value: item.id,
      label: item.title,
      description: collectionFacts(item),
    })),
    value: items.filter((item) => item.entry_id !== null).map((item) => item.id),
    search: { label: m.collectionsFilter(), empty: m.collectionsFilterEmpty() },
    add: { label: m.collectionsNew(), name: "title", maxlength: 160, submit },
  } as const;
}
