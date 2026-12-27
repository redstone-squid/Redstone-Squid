import type { APIContext } from "astro";
import { loadEveryPage } from "@/api-client/pagination";
import { minecraftVersionsList } from "@/generated/sdk.gen";
import type { VersionDetail } from "@/generated/types.gen";

/** When each major release of an edition, such as 1.21, came out, where that is known. */
export async function majorReleases(
  { locals }: Pick<APIContext, "locals">,
  edition: VersionDetail["edition"],
) {
  const versions = await loadEveryPage((cursor) =>
    minecraftVersionsList({ client: locals.api, query: { cursor, page_size: 50 } }),
  );
  return versions.flatMap((version) =>
    version.edition === edition && version.patch === 0 && version.released_at != null
      ? [{ label: `${String(version.major)}.${String(version.minor)}`, date: version.released_at }]
      : [],
  );
}
