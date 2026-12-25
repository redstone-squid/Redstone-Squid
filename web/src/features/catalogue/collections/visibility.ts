import * as m from "@/locales/messages.gen";
import type { CollectionVisibility } from "@/generated/types.gen";

const collectionVisibilityLabels = {
  private: m.collectionPrivate,
  unlisted: m.collectionUnlisted,
  public: m.collectionPublic,
} satisfies Record<CollectionVisibility, () => string>;
export const collectionVisibilityLabel = (visibility: CollectionVisibility): string =>
  collectionVisibilityLabels[visibility]();
