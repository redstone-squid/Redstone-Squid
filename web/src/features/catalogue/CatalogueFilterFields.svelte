<script lang="ts">
  import { partition } from "es-toolkit";
  import type { Snippet } from "svelte";
  import { integer } from "@/navigation/query";
  import { defineRoute } from "@/navigation/route";
  import type {
    RecordCategoryChoices,
    OpeningChoice,
    RecordFilterOption,
    SetMatchMode,
  } from "@/generated/types.gen";
  import { formatAlternatives, formatList } from "@/locales/format";
  import * as m from "@/locales/messages.gen";
  import {
    doorOrientationLabel,
    extenderDirectionLabel,
    restrictionTypeLabel,
  } from "@/locales/vocabulary.gen";
  import Link from "@/ui/content/Link.svelte";
  import Chip from "@/ui/feedback/Chip.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import Text from "@/ui/content/Text.svelte";
  import ChoiceGroup from "@/ui/forms/ChoiceGroup.svelte";
  import type { ChoiceOption } from "@/ui/forms/field";
  import SegmentedControl from "@/ui/navigation/SegmentedControl.svelte";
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
    EXTENDER_DIRECTIONS,
    type CatalogueFilters,
    filterFields,
    boundsFor,
    measurementsFor,
    type Bound,
    type Measurement,
    hasFilters,
    NO_FILTERS,
  } from "./records-route";

  type Props = {
    url: URL;
    filters: CatalogueFilters;
    kind: Parameters<typeof measurementsFor>[0];
    choices: Pick<
      RecordCategoryChoices,
      | "patterns"
      | "creators"
      | "tags"
      | "restrictions"
      | "door_orientations"
      | "extender_directions"
    > & { openings: (OpeningChoice | string)[] };
    pending?: boolean;
    failed?: boolean;
    searchLabel?: string;
    openingError?: string;
    queryError?: string;
    builds?: boolean;
  };
  let {
    url,
    filters,
    kind,
    choices,
    pending = false,
    failed = false,
    searchLabel,
    queryError,
    openingError,
    builds = false,
  }: Props = $props();
  type NameOptions = { match?: SetMatchMode; name?: (value: string) => string };
  const nav = $derived(defineRoute(url.pathname, { ...filterFields, page: integer }).at(url));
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
  const status = $derived(failed ? m.recordsFilterFailed() : m.recordsFilterLoading());
  const search = (label: string) => ({ label, empty: m.recordsFilterNoChoices() });

  const door = $derived(kind === "door");
  // Whether the other filters leave nothing to choose; never while the choices load.
  const exhausted = (list: { available?: boolean }[]) =>
    !pending && list.every((option) => option.available === false);
  const empty = $derived({
    doorType: !pending && choices.door_orientations.length === 0,
    direction: !pending && choices.extender_directions.length === 0,
    pattern: exhausted(choices.patterns),
    restrictions: exhausted(choices.restrictions),
    creator: exhausted(choices.creators),
    tags: exhausted(choices.tags),
  });
  const measures = $derived(measurementsFor(kind));
  const measureGroups = $derived(
    [
      { title: m.recordsFilterSize(), fields: measures.size, unit: m.recordsFilterBlocks() },
      { title: m.recordsFilterSpeed(), fields: measures.speed, unit: m.recordsFilterTicks() },
    ]
      .filter((group) => group.fields.length > 0)
      .map((group) => ({ ...group, bounds: boundsFor(group.fields) })),
  );
  const measureLabel = (field: Measurement) =>
    searchFieldLabel(field === "length" ? "extender_length" : field) ?? metricLabel(field);
  const chip = (filter: string, label: string, clear: Parameters<typeof go>[0]) => ({
    label,
    removeLabel: m.recordsFilterClear({ filter }),
    removeHref: go(clear),
  });
  // The filters behind "More", each shown as a chip so the row still says what is applied.
  const more = $derived([
    ...(filters.creators.length === 0
      ? []
      : [
          chip(
            m.recordsFilterCreator(),
            m.recordsFilterChip({
              filter: m.recordsFilterCreator(),
              value: named(filters.creators, (count) => m.recordsFilterCreatorCount({ count }), {
                match: filters.creatorMatch,
                name: (value) => creatorNames.get(value) ?? unknownCreator,
              }),
            }),
            { creator: null, creator_match: null },
          ),
        ]),
    ...(filters.tags.length === 0
      ? []
      : [
          chip(
            m.recordsTags(),
            m.recordsFilterChip({
              filter: m.recordsTags(),
              value: named(filters.tags, (count) => m.recordsFilterTagCount({ count })),
            }),
            { tag: null },
          ),
        ]),
    ...measureGroups.flatMap(({ fields, unit }) =>
      fields.flatMap((field) => {
        const min = filters.measurements[`${field}_min`];
        const max = filters.measurements[`${field}_max`];
        if (min === undefined && max === undefined) return [];
        const label = measureLabel(field);
        return [
          chip(
            label,
            min === undefined
              ? m.recordsFilterAtMost({ field: label, max: max ?? 0, unit })
              : max === undefined
                ? m.recordsFilterAtLeast({ field: label, min, unit })
                : min === max
                  ? m.recordsFilterEqual({ field: label, value: min, unit })
                  : m.recordsFilterBetween({ field: label, min, max, unit }),
            { [`${field}_min`]: null, [`${field}_max`]: null },
          ),
        ];
      }),
    ),
  ]);
  const any = { value: "", label: m.recordsFilterAny() };
  // A filter's default mode submits nothing, so it stays out of the URL.
  const matchModes = [
    ["any", m.recordsFilterMatchAny],
    ["all", m.recordsFilterMatchAll],
    ["exact", m.recordsFilterMatchExact],
  ] as const satisfies [SetMatchMode, () => string][];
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

{#snippet directionFields()}
  <ChoiceGroup
    name="direction"
    label={m.recordsFilterDirection()}
    labelVisibility="hidden"
    value={filters.direction ?? ""}
    options={[
      any,
      ...EXTENDER_DIRECTIONS.map((direction) => ({
        value: direction,
        label: extenderDirectionLabel(direction) ?? direction,
        disabled:
          !pending &&
          !choices.extender_directions.includes(direction) &&
          direction !== filters.direction,
      })),
    ]}
  />
  {@render note(empty.direction)}
{/snippet}

{#snippet match(name: string, value: SetMatchMode, fallback: SetMatchMode = "any")}
  <SegmentedControl
    mode="radio"
    label={m.recordsFilterMatch()}
    {name}
    value={value === fallback ? "" : value}
    items={matchModes.map(([mode, label]) => ({
      value: mode === fallback ? "" : mode,
      label: label(),
    }))}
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
  {@render match("restriction_match", filters.restrictionMatch, "all")}
  {#if restrictionOptions.length > 0}
    <ChoiceGroup
      type="checkbox"
      name="restriction"
      label={m.recordsFilterRestrictions()}
      labelVisibility="hidden"
      hint={filters.restrictionMatch === "exact"
        ? m.recordsFilterRestrictionsExactHint()
        : m.recordsFilterRestrictionsTiersHint()}
      options={restrictionOptions}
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
    hint={builds ? undefined : m.recordsFilterCreatorHint()}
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

{#if searchLabel}
  <SearchBox
    {...form(["q"])}
    class="basis-full"
    live
    compact
    label={searchLabel}
    placeholder={searchLabel}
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
{#if kind === "extender"}
  <FilterButton
    label={m.recordsFilterDirection()}
    value={filters.direction === null
      ? m.recordsFilterAny()
      : (extenderDirectionLabel(filters.direction) ?? filters.direction)}
    active={filters.direction !== null}
    muted={empty.direction}
    clearHref={go({ direction: null })}
    labels={{ clear: m.recordsFilterClear({ filter: m.recordsFilterDirection() }) }}
  >
    {@render panel(["direction"], m.recordsFilterDirection(), directionFields)}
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
  value={filters.restrictions.length > 0
    ? named(filters.restrictions, (count) => m.recordsFilterRestrictionCount({ count }), {
        match: filters.restrictionMatch,
      })
    : filters.restrictionMatch === "exact"
      ? m.recordsFilterUnrestricted()
      : m.recordsFilterAny()}
  active={filters.restrictions.length > 0 || filters.restrictionMatch === "exact"}
  muted={empty.restrictions}
  clearHref={go({ restriction: null, restriction_match: null })}
  labels={{ clear: m.recordsFilterClear({ filter: m.recordsFilterRestrictions() }) }}
>
  {@render panel(
    ["restriction", "restriction_match"],
    m.recordsFilterRestrictions(),
    restrictionFields,
  )}
</FilterButton>
<FilterButton label={m.recordsFilterMore()} active={more.length > 0} wide>
  <FilterPanel
    {...form(["creator", "creator_match", "tag", ...measureGroups.flatMap(({ bounds }) => bounds)])}
    title={m.recordsFilterMore()}
    applyLabel={m.recordsFilterApply()}
  >
    <Section title={m.recordsFilterCreator()} level={3}>{@render creatorFields()}</Section>
    <Section title={m.recordsTags()} level={3}>{@render tagFields()}</Section>
    {#each measureGroups as group (group.title)}
      <Section title={group.title} level={3}>
        {#each group.fields as field (field)}
          <FieldGroup label={measureLabel(field)} layout="row" compound>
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
      </Section>
    {/each}
  </FilterPanel>
</FilterButton>
{#each more as chip (chip.removeHref)}
  <Chip tone="accent" removeLabel={chip.removeLabel} removeHref={chip.removeHref}>{chip.label}</Chip
  >
{/each}
{#if !builds && hasFilters(filters)}
  <Link href={go(NO_FILTERS)} variant="standalone">{m.recordsClearFilters()}</Link>
{/if}
