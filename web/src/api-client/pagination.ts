import type { PageAnchor } from "@/generated/types.gen";
import { ApiError, type ApiResult, unwrap } from "./api-error";

type CursorPage<T> = { items: T[]; next: PageAnchor | null };

/** Read a full cursor listing. A broken chain must not return a partial list or loop forever. */
export async function loadEveryPage<T>(
  loadPage: (cursor: string | undefined) => Promise<ApiResult<CursorPage<T>>>,
): Promise<T[]> {
  const items: T[] = [];
  const seen = new Set<string>();
  let cursor: string | undefined;
  try {
    for (;;) {
      const page = unwrap(await loadPage(cursor));
      items.push(...page.items);
      if (page.next === null) return items;
      const next = page.next.cursor;
      if (next == null || next === "" || seen.has(next)) throw new ApiError(502);
      seen.add(next);
      cursor = next;
    }
  } catch (caught) {
    throw ApiError.from(caught);
  }
}
