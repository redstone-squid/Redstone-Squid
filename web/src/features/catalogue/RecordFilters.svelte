<script lang="ts">
  import { createQuery, keepPreviousData } from "@tanstack/svelte-query";
  import { partition } from "es-toolkit";
  import type { Snippet } from "svelte";
  import { unwrap } from "@/api-client/api-error";
  import { BrowserApi } from "@/api-client/mutation";
  import { recordsChoices } from "@/generated/sdk.gen";
  import type { RecordFilterOption } from "@/generated/types.gen";
  import { formatAlternatives, formatList } from "@/locales/format";
  import * as m from "@/locales/messages.gen";
  import { doorOrientationLabel, restrictionTypeLabel } from "@/locales/vocabulary.gen";
  import Link from "@/ui/content/Link.svelte";
  import Text from "@/ui/content/Text.svelte";
  import ChoiceGroup from "@/ui/forms/ChoiceGroup.svelte";
  import type { ChoiceOption } from "@/ui/forms/field";
  import { pageQueryClient } from "@/ui/lib/query-client";
  import SegmentedControl from "@/ui/navigation/SegmentedControl.svelte";
  import FilterBar from "@/ui/patterns/FilterBar.svelte";
  import FilterButton from "@/ui/patterns/FilterButton.svelte";
  import FilterPanel from "@/ui/patterns/FilterPanel.svelte";
  import SearchBox from "@/ui/patterns/SearchBox.svelte";
  import TextField from "@/ui/forms/TextField.svelte";
  import FieldGroup from "@/ui/forms/FieldGroup.svelte";
  import { metricLabel } from "./presentation";
  import { searchFieldLabel } from "@/locales/vocabulary.gen";
  import OpeningFilter from "./OpeningFilter.svelte";
  import {
    DOOR_TYPES,
    boundsFor,
    measurementsFor,
    type Bound,
    hasFilters,
    NO_FILTERS,
    readRecordsState,
    recordsFilterQuery,
    recordsRoute,
    type RecordsState,
  } from "./records-route";

  /**
   * The records listing's filters: for doors, the opening on a row of its own, then one pill
   * per question: door type for doors, pattern, restrictions, creator and tags. The pills depend
   * only on the build kind, so the row stays put as filters change. A pill whose other filters
   * leave nothing to choose is muted but still opens and says so. Door types, patterns and
   * restrictions keep every option in place and disable those that would match nothing; the
   * long creator and tag lists leave those out.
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
    queryError?: string;
  };
  let props: Props = $props();
  type NameOptions = { match?: RecordsState["patternMatch"]; name?: (value: string) => string };

  // The bar keeps its own address, since swapping the results doesn't reload it. It asks for
  // the choices of what the page listed, so a rejected opening or a series' fallback criterion
  // narrows them as it narrowed the listing.
  // svelte-ignore state_referenced_locally
  let url = $state(props.url);
  // svelte-ignore state_referenced_locally
  let query = $state(recordsFilterQuery(props.state));
  // svelte-ignore state_referenced_locally
  let openingError = $state(props.openingError);
  // svelte-ignore state_referenced_locally
  let queryError = $state(props.queryError);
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
      patterns: [],
      restrictions: [],
      tags: [],
      creators: [],
    },
  );
  const pending = $derived(loaded.data === undefined);

  const nav = $derived(recordsRoute(filters.edition).at(url));
  // Changing what is listed starts again from the first page.
  const go = (changes: Parameters<typeof nav.update>[0]) => nav.update({ ...changes, page: null });
  const form = (fields: Parameters<typeof nav.form>[0]) => nav.form(fields, { page: null });

  // Chosen tags by name; a tag no listed record carries keeps its slug.
  const names = $derived(
    new Map(
      [...choices.patterns, ...choices.restrictions, ...choices.tags].map((option) => [
        option.value,
        option.name,
      ]),
    ),
  );
  const creatorNames = $derived(new Map(choices.creators.map(({ value, name }) => [value, name])));
  const unknownCreator = $derived(
    pending ? m.recordsFilterPending() : m.recordsFilterUnknownCreator(),
  );
  const named = (
    values: string[],
    many: (count: number) => string,
    { match = "all", name = (value) => names.get(value) ?? value }: NameOptions = {},
  ) =>
    values.length > 2
      ? many(values.length)
      : (match === "any" ? formatAlternatives : formatList)(values.map(name));
  // A chosen value missing from the list still gets a box, so applying the panel keeps it.
  const options = (
    list: RecordFilterOption[],
    chosen: string[],
    unknown?: string,
  ): ChoiceOption[] => [
    ...chosen
      .filter((value) => !list.some((option) => option.value === value))
      .map((value) => ({ value, label: unknown ?? value })),
    ...list.map((option) => ({
      value: option.value,
      label: option.name,
      // A chosen option stays enabled, so it can be unchecked.
      disabled: option.available === false && !chosen.includes(option.value),
      group:
        option.restriction_type == null ? undefined : restrictionTypeLabel(option.restriction_type),
    })),
  ];
  // Restrictions are listed by kind, broadest first, so related ones sit together.
  const restrictionOrder: Record<NonNullable<RecordFilterOption["restriction_type"]>, number> = {
    "wiring-placement": 0,
    component: 1,
    animated: 2,
    miscellaneous: 3,
  };
  const restrictionOptions = $derived(
    options(
      choices.restrictions.toSorted(
        (a, b) =>
          (a.restriction_type == null ? 4 : restrictionOrder[a.restriction_type]) -
          (b.restriction_type == null ? 4 : restrictionOrder[b.restriction_type]),
      ),
      filters.restrictions,
    ),
  );
  // Chosen creators come first, rather than somewhere in hundreds of names.
  const creatorOptions = $derived(
    options(
      partition(choices.creators, ({ value }) => filters.creators.includes(value)).flat(),
      filters.creators,
      unknownCreator,
    ),
  );
  const status = $derived(loaded.isError ? m.recordsFilterFailed() : m.recordsFilterLoading());
  const search = (label: string) => ({ label, empty: m.recordsFilterNoChoices() });

  const door = $derived(filters.kind === "door");
  // Whether the other filters leave nothing to choose; never while the choices load.
  const exhausted = (list: { available?: boolean }[]) =>
    !pending && list.every((option) => option.available === false);
  const empty = $derived({
    doorType: !pending && choices.door_orientations.length === 0,
    pattern: exhausted(choices.patterns),
    restrictions: exhausted(choices.restrictions),
    creator: exhausted(choices.creators),
    tags: exhausted(choices.tags),
  });
  const measures = $derived(measurementsFor(filters.kind));
  const measureGroups = $derived([
    { title: m.recordsFilterSize(), fields: measures.size, unit: m.recordsFilterBlocks() },
    { title: m.recordsFilterSpeed(), fields: measures.speed, unit: m.recordsFilterTicks() },
  ]);
  const any = { value: "", label: m.recordsFilterAny() };
</script>

{#snippet panel(fields: Parameters<typeof form>[0], title: string, children: Snippet)}
  {@const destination = form(fields)}
  <FilterPanel
    action={destination.action}
    hidden={destination.hidden}
    {title}
    applyLabel={m.recordsFilterApply()}
    {children}
  />
{/snippet}

{#snippet note(empty: boolean)}
  {#if pending}
    <Text size="sm" tone="muted">{status}</Text>
  {:else if empty}
    <Text size="sm" tone="muted">{m.recordsFilterNoneLeft()}</Text>
  {/if}
{/snippet}

{#snippet doorTypeFields()}
  <ChoiceGroup
    name="door_type"
    label={m.recordsFilterDoorType()}
    labelVisibility="hidden"
    value={filters.doorType ?? ""}
    options={[
      any,
      ...DOOR_TYPES.map((type) => ({
        value: type,
        label: doorOrientationLabel(type) ?? type,
        disabled:
          !pending && !choices.door_orientations.includes(type) && type !== filters.doorType,
      })),
    ]}
  />
  {@render note(empty.doorType)}
{/snippet}

{#snippet match(name: string, value: RecordsState["patternMatch"])}
  <SegmentedControl
    mode="radio"
    label={m.recordsFilterMatch()}
    {name}
    value={value === "any" ? "" : value}
    items={[
      { value: "", label: m.recordsFilterMatchAny() },
      { value: "all", label: m.recordsFilterMatchAll() },
      { value: "exact", label: m.recordsFilterMatchExact() },
    ]}
  />
{/snippet}

{#snippet patternFields()}
  {@render match("pattern_match", filters.patternMatch)}
  <ChoiceGroup
    type="checkbox"
    name="pattern"
    label={m.recordsFilterPattern()}
    labelVisibility="hidden"
    options={options(choices.patterns, filters.patterns)}
    value={filters.patterns}
    search={search(m.recordsFilterSearch())}
  />
  {@render note(empty.pattern)}
{/snippet}

{#snippet restrictionFields()}
  <SegmentedControl
    mode="radio"
    label={m.recordsFilterRestrictions()}
    name="restrictions"
    value={filters.unrestricted ? "none" : ""}
    items={[any, { value: "none", label: m.recordsFilterUnrestricted() }]}
  />
  {#if restrictionOptions.length > 0}
    <ChoiceGroup
      type="checkbox"
      name="restriction"
      label={m.recordsFilterRequiredRestrictions()}
      hint={m.recordsFilterRequiredRestrictionsHint()}
      options={restrictionOptions}
      disabled={filters.unrestricted}
      value={filters.restrictions}
      search={search(m.recordsFilterSearchRestrictions())}
    />
  {/if}
  {@render note(empty.restrictions)}
{/snippet}

{#snippet creatorFields()}
  {@render match("creator_match", filters.creatorMatch)}
  <ChoiceGroup
    type="checkbox"
    name="creator"
    label={m.recordsFilterCreator()}
    labelVisibility="hidden"
    hint={m.recordsFilterCreatorHint()}
    options={creatorOptions}
    value={filters.creators}
    search={search(m.recordsFilterSearchCreators())}
  />
  {@render note(empty.creator)}
{/snippet}

{#snippet tagFields()}
  <ChoiceGroup
    type="checkbox"
    name="tag"
    label={m.recordsTags()}
    labelVisibility="hidden"
    options={options(choices.tags, filters.tags)}
    value={filters.tags}
    search={search(m.recordsFilterSearch())}
  />
  {@render note(empty.tags)}
{/snippet}

<FilterBar
  name="records"
  data={{ query, openingError, queryError }}
  onswap={(next, data) => {
    url = next;
    query = data.query;
    openingError = data.openingError;
    queryError = data.queryError;
  }}
>
  {#if props.searchable}
    <SearchBox
      {...form(["q"])}
      class="basis-full"
      live
      compact
      label={m.recordsSearch()}
      placeholder={m.recordsSearch()}
      value={url.searchParams.get("q") ?? ""}
      submitLabel={m.navSearch()}
      clearLabel={m.navClearSearch()}
      error={queryError}
    />
  {/if}
  {#if door}
    <OpeningFilter
      opening={filters.opening}
      choices={pending ? undefined : choices.openings}
      error={openingError}
      form={form(["opening"])}
      href={(opening) => go({ opening })}
    />
    <FilterButton
      label={m.recordsFilterDoorType()}
      value={filters.doorType === null
        ? m.recordsFilterAny()
        : (doorOrientationLabel(filters.doorType) ?? filters.doorType)}
      active={filters.doorType !== null}
      muted={empty.doorType}
      clearHref={go({ door_type: null })}
      labels={{ clear: m.recordsFilterClear({ filter: m.recordsFilterDoorType() }) }}
    >
      {@render panel(["door_type"], m.recordsFilterDoorType(), doorTypeFields)}
    </FilterButton>
  {/if}
  <FilterButton
    label={m.recordsFilterPattern()}
    value={filters.patterns.length === 0
      ? m.recordsFilterAny()
      : named(filters.patterns, (count) => m.recordsFilterPatternCount({ count }), {
          match: filters.patternMatch,
        })}
    active={filters.patterns.length > 0}
    muted={empty.pattern}
    clearHref={go({ pattern: null, pattern_match: null })}
    labels={{ clear: m.recordsFilterClear({ filter: m.recordsFilterPattern() }) }}
  >
    {@render panel(["pattern", "pattern_match"], m.recordsFilterPattern(), patternFields)}
  </FilterButton>
  <FilterButton
    label={m.recordsFilterRestrictions()}
    value={filters.unrestricted
      ? m.recordsFilterUnrestricted()
      : filters.restrictions.length === 0
        ? m.recordsFilterAny()
        : named(filters.restrictions, (count) => m.recordsFilterRestrictionCount({ count }))}
    active={filters.unrestricted || filters.restrictions.length > 0}
    muted={empty.restrictions}
    clearHref={go({ restrictions: null, restriction: null })}
    labels={{ clear: m.recordsFilterClear({ filter: m.recordsFilterRestrictions() }) }}
  >
    {@render panel(
      ["restrictions", "restriction"],
      m.recordsFilterRestrictions(),
      restrictionFields,
    )}
  </FilterButton>
  <FilterButton
    label={m.recordsFilterCreator()}
    value={filters.creators.length === 0
      ? m.recordsFilterAny()
      : named(filters.creators, (count) => m.recordsFilterCreatorCount({ count }), {
          match: filters.creatorMatch,
          name: (value) => creatorNames.get(value) ?? unknownCreator,
        })}
    active={filters.creators.length > 0}
    muted={empty.creator}
    clearHref={go({ creator: null, creator_match: null })}
    labels={{ clear: m.recordsFilterClear({ filter: m.recordsFilterCreator() }) }}
  >
    {@render panel(["creator", "creator_match"], m.recordsFilterCreator(), creatorFields)}
  </FilterButton>
  <FilterButton
    label={m.recordsTags()}
    value={filters.tags.length === 0
      ? m.recordsFilterAny()
      : named(filters.tags, (count) => m.recordsFilterTagCount({ count }))}
    active={filters.tags.length > 0}
    muted={empty.tags}
    clearHref={go({ tag: null })}
    labels={{ clear: m.recordsFilterClear({ filter: m.recordsTags() }) }}
  >
    {@render panel(["tag"], m.recordsTagsTitle(), tagFields)}
  </FilterButton>
  {#each measureGroups.filter((group) => group.fields.length > 0) as group (group.title)}
    {@const bounds = boundsFor(group.fields)}
    {@const destination = form(bounds)}
    <FilterButton
      label={group.title}
      active={bounds.some((key) => filters.measurements[key] !== undefined)}
      clearHref={go(Object.fromEntries(bounds.map((key) => [key, null])))}
      labels={{ clear: m.recordsFilterClear({ filter: group.title }) }}
    >
      <FilterPanel {...destination} title={group.title} applyLabel={m.recordsFilterApply()}>
        {#each group.fields as field (field)}
          {@const label = searchFieldLabel(field) ?? metricLabel(field)}
          <FieldGroup {label} layout="row" compound>
            {#each ["min", "max"] as end (end)}
              {@const key = `${field}_${end}` as Bound}
              <TextField
                name={key}
                label={end === "min" ? m.recordsFilterMinimum() : m.recordsFilterMaximum()}
                value={String(filters.measurements[key] ?? "")}
                suffix={group.unit}
                width="sm"
                inputmode="numeric"
                pattern="[0-9]+"
              />
            {/each}
          </FieldGroup>
        {/each}
      </FilterPanel>
    </FilterButton>
  {/each}
  {#if hasFilters(filters)}
    <Link href={go(NO_FILTERS)} variant="standalone">{m.recordsClearFilters()}</Link>
  {/if}
</FilterBar>
