<script lang="ts">
  import type { BuildTagChoices, OpeningChoice } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import FilterBar from "@/ui/patterns/FilterBar.svelte";
  import { readBuildsState } from "./builds-route";
  import { hasFilters } from "@/features/catalogue/filters/catalogue-filters";
  import CatalogueFilterFields from "@/features/catalogue/filters/CatalogueFilterFields.svelte";

  type Props = {
    url: URL;
    choices: BuildTagChoices;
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
    choices={{
      ...data.choices,
      tags: data.choices.tags.filter(
        (option) => option.builds !== 0 || filters.tags.includes(option.value),
      ),
      creators: data.choices.creators ?? [],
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
