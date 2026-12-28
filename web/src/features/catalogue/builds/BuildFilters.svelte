<script lang="ts">
  import { omit } from "es-toolkit";
  import type { BuildTagChoice, BuildTagChoices, OpeningChoice } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import FilterBar from "@/ui/patterns/FilterBar.svelte";
  import { buildsQuery, readBuildsState } from "./builds-route";
  import { hasFilters } from "@/features/catalogue/filters/catalogue-filters";
  import CatalogueFilterFields from "@/features/catalogue/filters/CatalogueFilterFields.svelte";

  type Props = {
    url: URL;
    /** `creators` has only the chosen ones; `anyCreators` tells whether the full list has any. */
    choices: BuildTagChoices & { anyCreators: boolean };
    apiBaseUrl: string;
    /** Suggested door openings; empty unless the page lists doors. */
    openings: OpeningChoice[];
    /** Why the API rejected the opening expression; the listing then ignores it. */
    openingError?: string;
    /** Whether the secondary filters start unfolded. */
    moreOpen?: boolean;
    /** False when the page already lists one creator's builds. */
    creatorFilter?: boolean;
  };
  let props: Props = $props();

  // The bar keeps its own address and data, since swapping the results doesn't reload it.
  // svelte-ignore state_referenced_locally
  let url = $state(props.url);
  // svelte-ignore state_referenced_locally
  let data = $state({
    choices: props.choices,
    openings: props.openings,
    openingError: props.openingError,
  });
  const filters = $derived(readBuildsState(url.searchParams));

  let creators = $state.raw<BuildTagChoice[]>();
  let creatorsFailed = $state(false);
  let creatorsFor: string | undefined;

  /** Load the creators as their panel opens, unless they are already loaded for these filters. */
  async function loadCreators(): Promise<void> {
    const shown = data.openingError === undefined ? filters : { ...filters, opening: "" };
    // The creators offered don't depend on those chosen, so picking one keeps the list.
    const query = omit(buildsQuery(shown), ["sort", "creator_name_id", "creator_match"]);
    const key = JSON.stringify(query);
    if (key === creatorsFor) return;
    creatorsFor = key;
    creatorsFailed = false;
    try {
      const { loadCreatorChoices } = await import("./creator-choices");
      const found = await loadCreatorChoices(props.apiBaseUrl, query);
      if (key === creatorsFor) creators = found;
    } catch {
      // Opening the panel again retries.
      if (key !== creatorsFor) return;
      creatorsFor = undefined;
      creatorsFailed = true;
    }
  }
</script>

<FilterBar
  name="builds"
  {data}
  onswap={(next, swapped) => {
    url = next;
    data = swapped;
  }}
>
  <CatalogueFilterFields
    moreOpen={props.moreOpen}
    {url}
    {filters}
    filtered={hasFilters(filters) || url.searchParams.has("q")}
    kind={filters.kind ?? "all"}
    builds
    creatorFilter={props.creatorFilter}
    creatorList={{
      any: data.choices.anyCreators,
      pending: creators === undefined,
      failed: creatorsFailed,
      load: () => void loadCreators(),
    }}
    choices={{
      ...data.choices,
      tags: data.choices.tags.filter(
        (option) => option.builds !== 0 || filters.tags.includes(option.value),
      ),
      creators: creators ?? data.choices.creators ?? [],
      door_orientations: data.choices.door_orientations ?? [],
      extender_directions: data.choices.extender_directions ?? [],
      attachments: data.choices.attachments ?? [],
      openings: data.openings,
    }}
    searchLabel={m.navSearchBuilds()}
    searchExample={m.buildsSearchExample()}
    openingError={data.openingError}
  />
</FilterBar>
