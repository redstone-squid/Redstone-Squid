import { unwrap } from "@/api-client/api-error";
import { BrowserApi } from "@/api-client/mutation";
import { buildsChoices } from "@/generated/sdk.gen";
import type { BuildsChoicesData, BuildTagChoice } from "@/generated/types.gen";

/** The creators of the builds matching `query`. Imported on demand, to keep the API client out of the filter bar. */
export async function loadCreatorChoices(
  apiBaseUrl: string,
  query: BuildsChoicesData["query"],
): Promise<BuildTagChoice[]> {
  const { client } = new BrowserApi(apiBaseUrl);
  return unwrap(await buildsChoices({ client, query })).creators ?? [];
}
