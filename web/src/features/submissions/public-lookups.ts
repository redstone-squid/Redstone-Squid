import { unwrap } from "@/api-client/api-error";
import type { BrowserApi } from "@/api-client/mutation";
import { buildsGet, buildsList, buildsReviewDoorExpansion } from "@/generated/sdk.gen";
import type { DoorParameterization, PublicBuildSummary } from "@/generated/types.gen";
import * as m from "@/locales/messages.gen";
import { catalogueReference } from "@/locales/openings";
import type { ComboboxOption } from "@/ui/forms/field";
import type { Opening } from "./expansion";

const buildChoice = (build: PublicBuildSummary): ComboboxOption => ({
  value: String(build.id),
  label: m.draftBuildChoice({
    name: build.given_name ?? catalogueReference(build.catalogue_name),
    id: build.id,
  }),
});

/**
 * The public endpoints the form's controls ask while someone fills them in. `sourceBuildId` is
 * the build an edit changes, which the build search leaves out.
 */
export function publicLookups({ client }: BrowserApi, sourceBuildId?: number | null) {
  // These requests are anonymous. With a cookie the expansion review would need a CSRF token.
  const anonymous = { client, credentials: "omit" } as const;
  return {
    reviewExpansion: async (expansion: DoorParameterization, opening: Opening) =>
      unwrap(await buildsReviewDoorExpansion({ ...anonymous, body: { expansion, opening } })),
    builds: {
      search: async (query: string, signal: AbortSignal) =>
        unwrap(
          await buildsList({ ...anonymous, signal, query: { q: query, page_size: 10 } }),
        ).items.flatMap((build) => (build.id === sourceBuildId ? [] : [buildChoice(build)])),
      describe: async (id: number) =>
        buildChoice(unwrap(await buildsGet({ ...anonymous, path: { build_id: id } }))),
    },
  };
}
