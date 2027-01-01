<script lang="ts">
  import type { Snippet } from "svelte";
  import { createQuery, keepPreviousData } from "@tanstack/svelte-query";
  import { unwrap } from "@/api-client/api-error";
  import { BrowserApi } from "@/api-client/mutation";
  import { recordsChoices } from "@/generated/sdk.gen";
  import * as m from "@/locales/messages.gen";
  import { pageQueryClient } from "@/ui/lib/query-client";
  import FilterBar from "@/ui/patterns/FilterBar.svelte";
  import CatalogueFilterFields from "@/features/catalogue/filters/CatalogueFilterFields.svelte";
  import {
    hasRecordFilters,
    readRecordsState,
    recordsFilterQuery,
    recordsRoute,
    restrictionQuery,
    type RecordsState,
  } from "./records-route";

  /**
   * The records listing's search, criterion and filters. Doors show their sizes, types and
   * restrictions in named rows, with a menu for each kind of restriction and popular ones a click
   * away; every other filter is a pill.
   * Creator, tags and measurements follow a "More filters" toggle, folded away unless in use.
   * What is offered depends only on the build kind, so it stays put as filters change. A pill whose other filters leave nothing to choose
   * is muted but still opens and says so. Door types, patterns and restrictions keep
   * every option in place and disable those that would match nothing; the long creator and tag
   * lists leave those out.
   *
   * The choices are slow to compute, so the bar fetches them once hydrated rather than holding up
   * the listing. Until they arrive, pills show their values from the URL and panels list only
   * the chosen values. Hydrated, the `FilterBar` applies each change in
   * place and the bar fetches the new choices.
   */
  type Props = {
    url: URL;
    /** The listing the page loaded, which may differ from `url` after the page's fallbacks. */
    state: RecordsState;
    apiBaseUrl: string;
    /** Why the API rejected the opening expression; the listing then ignores it. */
    openingError?: string;
    searchable?: boolean;
    /** Whether the secondary filters start unfolded. */
    moreOpen?: boolean;
    /** The page's `RecordCriterionPicker`, which stays static HTML. */
    criterion?: Snippet;
  };
  let props: Props = $props();
  // The bar keeps its own address, since swapping the results doesn't reload it. It asks for
  // the choices of what the page listed, so a rejected opening or a series' fallback criterion
  // narrows them as it narrowed the listing.
  // svelte-ignore state_referenced_locally
  let url = $state(props.url);
  // svelte-ignore state_referenced_locally
  let query = $state(recordsFilterQuery(props.state));
  // svelte-ignore state_referenced_locally
  let openingError = $state(props.openingError);
  const filters = $derived(readRecordsState(props.state.edition, url.searchParams));

  // svelte-ignore state_referenced_locally
  const api = new BrowserApi(props.apiBaseUrl);
  const loaded = createQuery(
    () => ({
      queryKey: ["records-choices", query],
      queryFn: async ({ signal }) =>
        unwrap(await recordsChoices({ client: api.client, query, signal })),
      // The previous choices stay up while the next ones load, so pills don't flicker.
      placeholderData: keepPreviousData,
      staleTime: 5 * 60_000,
    }),
    () => pageQueryClient(),
  );
  const choices = $derived(
    loaded.data ?? {
      criteria: [],
      openings: [],
      door_orientations: [],
      extender_directions: [],
      patterns: [],
      restrictions: [],
      tags: [],
      creators: [],
      attachments: [],
    },
  );
  const pending = $derived(loaded.data === undefined);
</script>

<FilterBar
  name="records"
  data={{ query, openingError }}
  onswap={(next, data) => {
    url = next;
    query = data.query;
    openingError = data.openingError;
  }}
>
  <CatalogueFilterFields
    moreOpen={props.moreOpen}
    {url}
    {filters}
    filtered={hasRecordFilters(filters)}
    kind={filters.kind}
    {choices}
    {pending}
    failed={loaded.isError}
    {openingError}
    criterion={props.criterion}
    searchLabel={props.searchable ? m.recordsSearch() : undefined}
    restrictionHref={(restrictions) =>
      recordsRoute(filters.edition)
        .at(url)
        .update({ ...restrictionQuery({ ...filters, restrictions }, filters), page: null })}
  />
</FilterBar>
