import type { Client } from "@/generated/client";
import { collectionsList } from "@/generated/sdk.gen";
import type { CatalogueTarget, CreatorTarget } from "@/generated/types.gen";
import { loadEveryPage } from "./pagination";

/** Each of the visitor's collections (at most 200), including its entry for this item, if any. */
export function collectionsFor(
  client: Client,
  target: CatalogueTarget | CreatorTarget,
  options: { headers?: { Cookie: string }; signal?: AbortSignal },
) {
  const filter =
    target.kind === "creator" ? { creator_id: target.id } : { [`${target.kind}_id`]: target.id };
  return loadEveryPage((cursor) =>
    collectionsList({ client, ...options, query: { ...filter, cursor, page_size: 50 } }),
  );
}
