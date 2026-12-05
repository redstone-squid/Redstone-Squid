<script lang="ts">
  import type { Snippet } from "svelte";
  import { SvelteURL } from "svelte/reactivity";
  import type { RecordCategoryChoices, RecordFilterMenu } from "@/generated/types.gen";
  import { formatList } from "@/locales/format";
  import * as m from "@/locales/messages.gen";
  import { doorOrientationLabel } from "@/locales/vocabulary.gen";
  import Link from "@/ui/content/Link.svelte";
  import ChoiceGroup from "@/ui/forms/ChoiceGroup.svelte";
  import SegmentedControl from "@/ui/navigation/SegmentedControl.svelte";
  import FilterBar from "@/ui/patterns/FilterBar.svelte";
  import FilterButton from "@/ui/patterns/FilterButton.svelte";
  import FilterPanel from "@/ui/patterns/FilterPanel.svelte";
  import SearchBox from "@/ui/patterns/SearchBox.svelte";
  import OpeningFilter from "./OpeningFilter.svelte";
  import {
    CRITERION_COLUMNS,
    DOOR_TYPES,
    hasFilters,
    NO_FILTERS,
    readRecordsState,
    recordFilterRoute,
    recordsRoute,
    type RecordsState,
  } from "./records-route";

  /** Apply structural filters in place and link to searchable tag and creator choices. */
  type Props = {
    url: URL;
    state: RecordsState;
    choices: RecordCategoryChoices;
    /** Why the API rejected the opening expression; the listing then ignores it. */
    openingError?: string;
  };
  let props: Props = $props();

  // The bar keeps its own address and choices, since swapping the results doesn't reload it.
  // svelte-ignore state_referenced_locally
  let url = $state(props.url);
  // svelte-ignore state_referenced_locally
  let choices = $state(props.choices);
  // svelte-ignore state_referenced_locally
  let openingError = $state(props.openingError);
  const filters = $derived(readRecordsState(props.state.edition, url.searchParams));

  const nav = $derived(recordsRoute(filters.edition).at(url));
  // Changing what is listed starts again from the first page.
  const go = (changes: Parameters<typeof nav.update>[0]) => nav.update({ ...changes, page: null });
  const form = (fields: Parameters<typeof nav.form>[0]) => nav.form(fields, { page: null });

  const names = $derived(new Map(choices.selected_tags.map(({ value, name }) => [value, name])));
  const named = (slugs: string[], many: (count: number) => string) =>
    slugs.length > 2
      ? many(slugs.length)
      : formatList(slugs.map((slug) => names.get(slug) ?? slug));

  const selectedTags = (slugs: string[]) =>
    slugs.map((value) => ({ value, label: names.get(value) ?? value }));
  const creator = $derived(
    choices.selected_creators.find(({ value }) => Number(value) === filters.creator),
  );
  const doorTypes = $derived(
    DOOR_TYPES.filter(
      (type) => choices.door_orientations.includes(type) || type === filters.doorType,
    ),
  );

  function find(menu: RecordFilterMenu) {
    const target = new SvelteURL(url.href);
    const route = recordFilterRoute(filters.edition);
    target.pathname = route.path;
    const fallback = CRITERION_COLUMNS.find((criterion) => choices.criteria.includes(criterion));
    const criterion =
      filters.view === "series" &&
      !target.searchParams.has("criterion") &&
      !choices.criteria.includes("smallest") &&
      fallback !== undefined
        ? [fallback]
        : undefined;
    return route.at(target).form(["q"], {
      menu,
      criterion,
      page: null,
      opening: openingError === undefined ? undefined : null,
    });
  }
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

{#snippet browse(menu: RecordFilterMenu)}
  {@const destination = find(menu)}
  <SearchBox
    action={destination.action}
    hidden={destination.hidden}
    label={m.recordsFilterSearch()}
    submitLabel={m.recordsFilterSearch()}
    clearLabel={m.recordsFilterClearSearch()}
  />
{/snippet}

{#snippet doorTypeFields()}
  <ChoiceGroup
    name="door_type"
    label={m.recordsFilterDoorType()}
    labelVisibility="hidden"
    value={filters.doorType ?? ""}
    options={[
      any,
      ...doorTypes.map((type) => ({
        value: type,
        label: doorOrientationLabel(type) ?? type,
      })),
    ]}
  />
{/snippet}

{#snippet patternFields()}
  <SegmentedControl
    mode="radio"
    label={m.recordsFilterPatternMatch()}
    name="pattern_match"
    value={filters.patternMatch === "all" ? "all" : ""}
    items={[
      { value: "", label: m.recordsFilterMatchAny() },
      { value: "all", label: m.recordsFilterMatchAll() },
    ]}
  />
  {#if filters.patterns.length > 0}
    <ChoiceGroup
      type="checkbox"
      name="pattern"
      label={m.recordsFilterPattern()}
      labelVisibility="hidden"
      options={selectedTags(filters.patterns)}
      value={filters.patterns}
    />
  {/if}
{/snippet}

{#snippet restrictionFields()}
  <SegmentedControl
    mode="radio"
    label={m.recordsFilterRestrictions()}
    name="restrictions"
    value={filters.unrestricted ? "none" : ""}
    items={[any, { value: "none", label: m.recordsFilterUnrestricted() }]}
  />
  {#if filters.restrictions.length > 0}
    <ChoiceGroup
      type="checkbox"
      name="restriction"
      label={m.recordsFilterRequiredRestrictions()}
      help={{
        text: m.recordsFilterRequiredRestrictionsHint(),
        label: m.recordsFilterRequiredRestrictionsHelp(),
      }}
      options={selectedTags(filters.restrictions)}
      value={filters.restrictions}
    />
  {/if}
{/snippet}

{#snippet tagFields()}
  {#if filters.tags.length > 0}
    <ChoiceGroup
      type="checkbox"
      name="tag"
      label={m.recordsTags()}
      labelVisibility="hidden"
      options={selectedTags(filters.tags)}
      value={filters.tags}
    />
  {/if}
{/snippet}

<FilterBar
  name="records"
  data={{ choices, openingError }}
  onswap={(next, data) => {
    url = next;
    choices = data.choices;
    openingError = data.openingError;
  }}
>
  {#if filters.kind === "door"}
    <OpeningFilter
      opening={filters.opening}
      choices={choices.openings}
      error={openingError}
      form={form(["opening"])}
      href={(opening) => go({ opening })}
    />
  {/if}
  {#if filters.kind === "door" && (doorTypes.length > 1 || filters.doorType !== null)}
    <FilterButton
      label={m.recordsFilterDoorType()}
      value={filters.doorType === null
        ? m.recordsFilterAny()
        : (doorOrientationLabel(filters.doorType) ?? filters.doorType)}
      active={filters.doorType !== null}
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
      : named(filters.patterns, (count) => m.recordsFilterPatternCount({ count }))}
    active={filters.patterns.length > 0}
    clearHref={go({ pattern: null, pattern_match: null })}
    labels={{ clear: m.recordsFilterClear({ filter: m.recordsFilterPattern() }) }}
  >
    {@render browse("pattern")}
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
    clearHref={go({ restrictions: null, restriction: null })}
    labels={{ clear: m.recordsFilterClear({ filter: m.recordsFilterRestrictions() }) }}
  >
    {@render browse("restriction")}
    {@render panel(
      ["restrictions", "restriction"],
      m.recordsFilterRestrictions(),
      restrictionFields,
    )}
  </FilterButton>
  <FilterButton
    label={m.recordsFilterCreator()}
    value={filters.creator === null
      ? m.recordsFilterAny()
      : (creator?.name ?? m.recordsFilterUnknownCreator())}
    active={filters.creator !== null}
    clearHref={go({ creator: null })}
    labels={{ clear: m.recordsFilterClear({ filter: m.recordsFilterCreator() }) }}
  >
    {@render browse("creator")}
  </FilterButton>
  <FilterButton
    label={m.recordsTags()}
    value={filters.tags.length === 0
      ? m.recordsFilterAny()
      : named(filters.tags, (count) => m.recordsFilterTagCount({ count }))}
    active={filters.tags.length > 0}
    clearHref={go({ tag: null })}
    labels={{ clear: m.recordsFilterClear({ filter: m.recordsTags() }) }}
  >
    {@render browse("showcase")}
    {#if filters.tags.length > 0}
      {@render panel(["tag"], m.recordsTagsTitle(), tagFields)}
    {/if}
  </FilterButton>
  {#if hasFilters(filters)}
    <Link href={go(NO_FILTERS)} variant="standalone">{m.recordsClearFilters()}</Link>
  {/if}
</FilterBar>
