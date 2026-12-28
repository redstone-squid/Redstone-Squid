import { unwrap } from "@/api-client/api-error";
import { BrowserApi } from "@/api-client/mutation";
import { buildsCreators } from "@/generated/sdk.gen";
import type { BuildsCreatorsData, CreatorChoice } from "@/generated/types.gen";

/** The creators of the builds matching `query`. Imported on demand, to keep the API client out of the filter bar. */
export async function loadCreatorChoices(
  apiBaseUrl: string,
  query: BuildsCreatorsData["query"],
): Promise<CreatorChoice[]> {
  const { client } = new BrowserApi(apiBaseUrl);
  return unwrap(await buildsCreators({ client, query }));
}
