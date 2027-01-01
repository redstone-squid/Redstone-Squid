<script lang="ts">
  import RotateCcw from "@lucide/svelte/icons/rotate-ccw";
  import { partition } from "es-toolkit";
  import type { ComponentProps, Snippet } from "svelte";
  import { integer, lowercase } from "@/navigation/query";
  import { appearanceRoute } from "@/navigation/site";
  import { defineRoute } from "@/navigation/route";
  import type {
    AttachmentKind,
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
  import Button from "@/ui/actions/Button.svelte";
  import Text from "@/ui/content/Text.svelte";
  import ChoiceGroup from "@/ui/forms/ChoiceGroup.svelte";
  import type { ChoiceOption } from "@/ui/forms/field";
  import SegmentedControl from "@/ui/navigation/SegmentedControl.svelte";
  import FilterButton from "@/ui/patterns/FilterButton.svelte";
  import FilterMore from "@/ui/patterns/FilterMore.svelte";
  import FilterRow from "@/ui/patterns/FilterRow.svelte";
  import FilterRows from "@/ui/patterns/FilterRows.svelte";
  import FilterPanel from "@/ui/patterns/FilterPanel.svelte";
  import FilterTags from "@/ui/patterns/FilterTags.svelte";
  import SearchBox from "@/ui/patterns/SearchBox.svelte";
  import TextField from "@/ui/forms/TextField.svelte";
  import FieldGroup from "@/ui/forms/FieldGroup.svelte";
  import { metricLabel } from "@/features/catalogue/measurements";
  import { searchFieldLabel } from "@/locales/vocabulary.gen";
  import OpeningFilter from "./OpeningFilter.svelte";
  import {
    DEFAULT_RESTRICTIONS,
    popularRestrictionKinds,
    popularRestrictions,
  } from "./restriction-names";
  import {
    ATTACHMENTS,
    DOOR_TYPES,
    EXTENDER_DIRECTIONS,
    type CatalogueFilters,
    filterFields,
    boundsFor,
    measurementsFor,
    type Bound,
    NO_FILTERS,
  } from "./catalogue-filters";

  /** `builds` counts the builds that have the option, on the builds page. */
  type Option = RecordFilterOption & { builds?: number | null };
  type Props = {
    url: URL;
    filters: CatalogueFilters;
    kind: Parameters<typeof measurementsFor>[0];
    choices: Pick<
      RecordCategoryChoices,
      "door_orientations" | "extender_directions" | "attachments"
    > &
      Record<"patterns" | "creators" | "tags" | "restrictions", Option[]> & {
        openings: (OpeningChoice | string)[];
      };
    pending?: boolean;
    failed?: boolean;
    searchLabel?: string;
    /** An example search, shown in the empty box in place of the label. */
    searchExample?: string;
    openingError?: string;
    /** Whether any filter is set, which offers to clear them. */
    filtered: boolean;
    builds?: boolean;
    creatorFilter?: boolean;
    /**
     * Set when the creators load once their panel opens, by calling `load`. Until then
     * `choices.creators` has only the chosen ones, and `any` tells whether there are more.
     */
    creatorList?: { any: boolean; pending: boolean; failed: boolean; load: () => void };
    /** Whether the secondary filters start unfolded, as the visitor last left them. */
    moreOpen?: boolean;
    /** Shown between the search and the filters. */
    criterion?: Snippet;
    /** The listing with these restrictions. Doors then lay out their filters in named rows. */
    restrictionHref?: (restrictions: string[]) => string;
  };
  let {
    url,
    filters,
    kind,
    choices,
    pending = false,
    failed = false,
    searchLabel,
    searchExample = searchLabel,
    openingError,
    filtered,
    builds = false,
    creatorFilter = true,
    creatorList,
    moreOpen = false,
    criterion,
    restrictionHref,
  }: Props = $props();
  type NameOptions = { match?: SetMatchMode; name?: (value: string) => string };
  const nav = $derived(defineRoute(url.pathname, { ...filterFields, page: integer }).at(url));
  const go = (changes: Parameters<typeof nav.update>[0]) => nav.update({ ...changes, page: null });
  const form = (fields: Parameters<typeof nav.form>[0]) => nav.form(fields, { page: null });
  type Filter = Pick<
    ComponentProps<typeof FilterButton>,
    "label" | "value" | "active" | "muted" | "folded" | "shape" | "onopen"
  > & {
    fields: Parameters<typeof form>[0];
    /** The fields' other values, which the panel doesn't show but must keep. */
    kept?: [string, string][];
    /** Where clearing leads, when that is not just without `fields`. */
    clearHref?: string;
    /** The panel's heading, when it says more than the pill. */
    title?: string;
  };
  // Chosen tags by name; a tag no listed record carries keeps its slug.
  const names = $derived(
    new Map([
      ...[...choices.patterns, ...choices.restrictions, ...choices.tags].map(
        (option) => [option.value, option.name] as const,
      ),
      ...(builds ? [] : popularRestrictions()),
    ]),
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
    values.length === 0
      ? m.recordsFilterAny()
      : values.length > 2
        ? many(values.length)
        : (match === "any" ? formatAlternatives : formatList)(values.map(name));
  // Choices are counted as "any" and "all" match them. "Exact" also rules out builds with any other
  // tag of the kind, so its counts would promise too much.
  const unavailable = ({ available, builds }: Pick<Option, "available" | "builds">) =>
    available === false || builds === 0;
  // A chosen value missing from the list still gets a box, so applying the panel keeps it.
  const options = (
    list: Option[],
    chosen: string[],
    { unknown, counted = false }: { unknown?: string; counted?: boolean } = {},
  ): ChoiceOption[] => [
    ...chosen
      .filter((value) => !list.some((option) => option.value === value))
      .map((value) => ({ value, label: unknown ?? names.get(value) ?? value })),
    ...list.map((option) => ({
      value: option.value,
      label: option.name,
      // A chosen option stays enabled, so it can be unchecked.
      disabled: unavailable(option) && !chosen.includes(option.value),
      count:
        counted && option.builds != null
          ? m.recordsFilterOptionCount({ count: option.builds })
          : undefined,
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
  const listed = $derived(
    options(
      choices.restrictions.toSorted(
        (a, b) =>
          (a.restriction_type == null ? 4 : restrictionOrder[a.restriction_type]) -
          (b.restriction_type == null ? 4 : restrictionOrder[b.restriction_type]),
      ),
      filters.restrictions,
      { counted: filters.restrictionMatch !== "exact" },
    ),
  );
  // Records list what they assume and what people pick most before the rest.
  const restrictionOptions = $derived.by(() => {
    if (builds) return listed;
    const popular = popularRestrictions();
    const under = (group: string, slugs: string[]) =>
      slugs.flatMap((slug) => {
        const option = listed.find(({ value }) => value === slug);
        return option === undefined
          ? []
          : [{ ...option, label: names.get(slug) ?? option.label, group }];
      });
    return [
      ...under(m.recordsFilterDefaults(), [...DEFAULT_RESTRICTIONS]),
      ...under(m.recordsPopular(), popular.keys().toArray()),
      ...listed.filter(({ value }) => !DEFAULT_RESTRICTIONS.includes(value) && !popular.has(value)),
    ];
  });
  // Doors on the records page show their choices in named rows, others as pills.
  const rows = $derived(kind === "door" && restrictionHref !== undefined);
  const unsaid = $derived(
    filters.restrictions.filter((slug) => !DEFAULT_RESTRICTIONS.includes(slug)),
  );
  // The pill abbreviates the records page's defaults, so it has room for what was picked.
  const restrictionText = $derived.by(() => {
    const { restrictions, restrictionMatch } = filters;
    if (restrictions.length === 0 && restrictionMatch === "exact")
      return m.recordsFilterUnrestricted();
    const many = (count: number) => m.recordsFilterRestrictionCount({ count });
    if (
      builds ||
      restrictionMatch === "any" ||
      !DEFAULT_RESTRICTIONS.every((slug) => restrictions.includes(slug))
    )
      return named(restrictions, many, { match: restrictionMatch });
    return unsaid.length === 0
      ? m.recordsFilterDefaultsShort()
      : m.recordsFilterWithDefaults({ restrictions: named(unsaid, many) });
  });
  const restricted = $derived(
    builds
      ? filters.restrictions.length > 0 || filters.restrictionMatch === "exact"
      : url.searchParams.has("restriction") || url.searchParams.has("restriction_match"),
  );
  // The one-click restrictions under the menus.
  const quickRestrictions = $derived(
    [
      "full-seamless",
      "no-slime-blocks",
      "no-observers",
      "dentless",
      "full-floor-hipster",
      "expandable",
    ].map((slug) => {
      const current = filters.restrictions.includes(slug);
      return {
        label: names.get(slug) ?? slug,
        current,
        href:
          restrictionHref?.(
            current
              ? filters.restrictions.filter((other) => other !== slug)
              : [...filters.restrictions, slug],
          ) ?? "",
      };
    }),
  );
  // Rows give each kind of restriction its own menu. Location and direction are the only
  // miscellaneous restrictions, so that menu is named after them and holds the page's defaults.
  const restrictionMenus = $derived.by(() => {
    const kinds = new Map([
      ...DEFAULT_RESTRICTIONS.map((slug) => [slug, "miscellaneous"] as const),
      ...popularRestrictionKinds,
      ...choices.restrictions.map((option) => [option.value, option.restriction_type] as const),
    ]);
    const exact = filters.restrictionMatch === "exact";
    const common = new Set([...DEFAULT_RESTRICTIONS, ...popularRestrictions().keys()]);
    return (["wiring-placement", "component", "animated", "miscellaneous", null] as const).flatMap(
      (type) => {
        const inMenu = (slug: string) => (kinds.get(slug) ?? null) === type;
        const [chosen, others] = partition(filters.restrictions, inMenu);
        const list = choices.restrictions.filter(({ value }) => inMenu(value));
        // A less common restriction has no known kind until the choices load.
        if (type === null && chosen.length === 0) return [];
        const location = type === "miscellaneous";
        const usual =
          location &&
          chosen.length === DEFAULT_RESTRICTIONS.length &&
          DEFAULT_RESTRICTIONS.every((slug) => chosen.includes(slug));
        const [first, rest] = partition(
          options(list, chosen, { counted: !exact }).map((option) => ({
            ...option,
            label: names.get(option.value) ?? option.label,
            group: undefined,
          })),
          ({ value }) => common.has(value),
        );
        return [
          {
            type,
            label: location
              ? m.recordsFilterLocation()
              : type === null
                ? m.recordsFilterOtherRestrictions()
                : (restrictionTypeLabel(type) ?? type),
            options: [...first, ...rest],
            chosen,
            others,
            value: usual
              ? m.recordsFilterDefaultsShort()
              : chosen.length === 0 && exact
                ? m.recordsFilterNone()
                : named(chosen, (count) => m.recordsFilterRestrictionCount({ count }), {
                    match: filters.restrictionMatch,
                  }),
            active: !usual && (chosen.length > 0 || (location && exact)),
            empty: exhausted(list),
            clearHref: restrictionHref?.(
              location && exact ? [...DEFAULT_RESTRICTIONS, ...others] : others,
            ),
          },
        ];
      },
    );
  });
  // Chosen creators come first, rather than somewhere in hundreds of names.
  const creatorOptions = $derived(
    options(
      partition(choices.creators, ({ value }) => filters.creators.includes(value)).flat(),
      filters.creators,
      { unknown: unknownCreator },
    ),
  );
  const search = (label: string) => ({
    label,
    empty: m.recordsFilterNoChoices(),
    focusOnOpen: true,
  });

  const attachmentLabels: Record<AttachmentKind, () => string> = {
    image: m.recordsFilterImage,
    video: m.recordsFilterVideo,
    schematic: m.recordsFilterSchematic,
  };

  const door = $derived(kind === "door");
  // Whether the other filters leave nothing to choose; never while the choices load.
  const exhausted = (list: Option[]) => !pending && list.every(unavailable);
  const empty = $derived({
    doorType: !pending && choices.door_orientations.length === 0,
    direction: !pending && choices.extender_directions.length === 0,
    pattern: exhausted(choices.patterns),
    restrictions: exhausted(choices.restrictions),
    creator: creatorList ? !creatorList.any : exhausted(choices.creators),
    tags: exhausted(choices.tags),
    media: !pending && choices.attachments.length === 0,
  });
  // The door types as links, for a row that shows them all.
  const doorTypes = $derived([
    {
      label: m.recordsFilterAny(),
      href: go({ door_type: null }),
      current: filters.doorType === null,
    },
    ...DOOR_TYPES.map((type) => ({
      label: doorOrientationLabel(type) ?? type,
      href: go({ door_type: lowercase(type) }),
      current: type === filters.doorType,
      disabled: !pending && !choices.door_orientations.includes(type) && type !== filters.doorType,
    })),
  ]);
  const measures = $derived(measurementsFor(kind));
  const measureGroups = $derived([
    { title: m.recordsFilterSize(), fields: measures.size, unit: m.recordsFilterBlocks() },
    { title: m.recordsFilterSpeed(), fields: measures.speed, unit: m.recordsFilterTicks() },
  ]);
  const activeCount = $derived(
    [
      filters.opening !== "",
      filters.doorType !== null,
      filters.patterns.length > 0,
      restricted,
      filters.creators.length > 0,
      filters.tags.length > 0,
      filters.attachments.length > 0,
      ...measureGroups.map(({ fields }) =>
        boundsFor(fields).some((key) => filters.measurements[key] !== undefined),
      ),
    ].filter(Boolean).length,
  );
  const any = { value: "", label: m.recordsFilterAny() };
  // A filter's default mode submits nothing, so it stays out of the URL. Records always send the
  // restrictions' mode, since no restriction fields at all mean the page's defaults.
  const matchModes = [
    ["any", m.recordsFilterMatchAny],
    ["all", m.recordsFilterMatchAll],
    ["exact", m.recordsFilterMatchExact],
  ] as const satisfies [SetMatchMode, () => string][];
  // Saved like the theme, so the next listing starts the same way.
  const remember = (open: boolean) => {
    fetch(appearanceRoute.href(), {
      method: "POST",
      body: new URLSearchParams({ filters: open ? "open" : "folded" }),
      redirect: "manual",
    }).catch(() => undefined);
  };
</script>

<!-- One filter as a pill whose panel edits `fields`, the query fields that clearing it removes. -->
{#snippet filter(
  { fields, label, title = label, kept = [], clearHref, ...state }: Filter,
  children: Snippet,
)}
  {@const destination = form(fields)}
  <FilterButton
    {label}
    {...state}
    clearHref={clearHref ?? go(Object.fromEntries(fields.map((field) => [field, null])))}
    labels={{ clear: m.recordsFilterClear({ filter: label }) }}
  >
    <FilterPanel
      action={destination.action}
      hidden={[...destination.hidden, ...kept]}
      {title}
      applyLabel={m.recordsFilterApply()}
      {children}
    />
  </FilterButton>
{/snippet}

{#snippet note(empty: boolean, load = { pending, failed })}
  {#if load.pending}
    <Text size="sm" tone="muted"
      >{load.failed ? m.recordsFilterFailed() : m.recordsFilterLoading()}</Text
    >
  {:else if empty}
    <Text size="sm" tone="muted">{m.recordsFilterNoneLeft()}</Text>
  {/if}
{/snippet}

{#snippet doorTypeFields()}
  <ChoiceGroup
    name="door_type"
    label={m.recordsFilterDoorType()}
    labelVisibility="hidden"
    value={filters.doorType === null ? "" : lowercase(filters.doorType)}
    options={[
      any,
      ...DOOR_TYPES.map((type) => ({
        value: lowercase(type),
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
    value={filters.direction === null ? "" : lowercase(filters.direction)}
    options={[
      any,
      ...EXTENDER_DIRECTIONS.map((direction) => ({
        value: lowercase(direction),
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

{#snippet match(name: string, value: SetMatchMode, fallback: SetMatchMode | null = "any")}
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
    options={options(choices.patterns, filters.patterns, {
      counted: filters.patternMatch !== "exact",
    })}
    value={filters.patterns}
    search={search(m.recordsFilterSearch())}
  />
  {@render note(empty.pattern)}
{/snippet}

{#snippet restrictionFields(label: string, offered: ChoiceOption[], value: string[], none: boolean)}
  {@render match("restriction_match", filters.restrictionMatch, builds ? "all" : null)}
  {#if offered.length > 0}
    <ChoiceGroup
      type="checkbox"
      name="restriction"
      {label}
      labelVisibility="hidden"
      hint={filters.restrictionMatch === "exact"
        ? m.recordsFilterRestrictionsExactHint()
        : m.recordsFilterRestrictionsTiersHint()}
      options={offered}
      {value}
      search={search(m.recordsFilterSearchRestrictions())}
    />
  {/if}
  {@render note(none)}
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
  {@render note(empty.creator, creatorList)}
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

{#snippet mediaFields()}
  <ChoiceGroup
    type="checkbox"
    name="has"
    label={m.recordsFilterMedia()}
    labelVisibility="hidden"
    options={ATTACHMENTS.map((kind) => ({
      value: kind,
      label: attachmentLabels[kind](),
      disabled:
        !pending && !choices.attachments.includes(kind) && !filters.attachments.includes(kind),
    }))}
    value={filters.attachments}
  />
  {@render note(empty.media)}
{/snippet}

{#snippet openingFilter()}
  <OpeningFilter
    row={rows}
    opening={filters.opening}
    choices={pending ? undefined : choices.openings}
    error={openingError}
    form={form(["opening"])}
    href={(opening) => go({ opening })}
  />
{/snippet}

{#snippet patternFilter()}
  {@render filter(
    {
      fields: ["pattern", "pattern_match"],
      label: m.recordsFilterPattern(),
      value: named(filters.patterns, (count) => m.recordsFilterPatternCount({ count }), {
        match: filters.patternMatch,
      }),
      active: filters.patterns.length > 0,
      muted: empty.pattern,
    },
    patternFields,
  )}
{/snippet}

{#snippet restrictionFilter()}
  {#snippet fields()}
    {@render restrictionFields(
      m.recordsFilterRestrictions(),
      restrictionOptions,
      filters.restrictions,
      empty.restrictions,
    )}
  {/snippet}
  {@render filter(
    {
      fields: ["restriction", "restriction_match"],
      label: m.recordsFilterRestrictions(),
      value: restrictionText,
      active: restricted,
      muted: empty.restrictions,
    },
    fields,
  )}
{/snippet}

{#snippet restrictionRow()}
  {#each restrictionMenus as menu (menu.type)}
    {#snippet fields()}
      {@render restrictionFields(menu.label, menu.options, menu.chosen, menu.empty)}
    {/snippet}
    {@render filter(
      {
        fields: ["restriction", "restriction_match"],
        kept: menu.others.map((slug) => ["restriction", slug]),
        shape: "box",
        label: menu.label,
        value: menu.value,
        active: menu.active,
        muted: menu.empty && menu.chosen.length === 0,
        clearHref: menu.clearHref,
      },
      fields,
    )}
  {/each}
  <FilterTags label={m.recordsPopular()} items={quickRestrictions} />
{/snippet}

{#snippet foldedFilters()}
  <!-- Most visits don't need creator, tags, media or measurements, so they fold away unless in use. -->
  {#if creatorFilter}
    {@render filter(
      {
        fields: ["creator", "creator_match"],
        folded: true,
        label: m.recordsFilterCreator(),
        value: named(filters.creators, (count) => m.recordsFilterCreatorCount({ count }), {
          match: filters.creatorMatch,
          name: (value) => creatorNames.get(value) ?? unknownCreator,
        }),
        active: filters.creators.length > 0,
        muted: empty.creator,
        onopen: creatorList?.load,
      },
      creatorFields,
    )}
  {/if}
  {@render filter(
    {
      fields: ["tag"],
      folded: true,
      label: m.recordsTags(),
      title: builds ? m.buildsTags() : m.recordsTagsTitle(),
      value: named(filters.tags, (count) => m.recordsFilterTagCount({ count })),
      active: filters.tags.length > 0,
      muted: empty.tags,
    },
    tagFields,
  )}
  {@render filter(
    {
      fields: ["has"],
      folded: true,
      label: m.recordsFilterMedia(),
      title: builds ? m.buildsFilterMediaTitle() : m.recordsFilterMediaTitle(),
      value:
        filters.attachments.length === 0
          ? m.recordsFilterAny()
          : formatList(filters.attachments.map((kind) => attachmentLabels[kind]())),
      active: filters.attachments.length > 0,
      muted: empty.media,
    },
    mediaFields,
  )}
  {#each measureGroups.filter((group) => group.fields.length > 0) as group (group.title)}
    {@const bounds = boundsFor(group.fields)}
    {#snippet boundFields()}
      {#each group.fields as field (field)}
        {@const label =
          searchFieldLabel(field === "length" ? "extender_length" : field) ?? metricLabel(field)}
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
    {/snippet}
    {@render filter(
      {
        fields: bounds,
        folded: true,
        label: group.title,
        active: bounds.some((key) => filters.measurements[key] !== undefined),
      },
      boundFields,
    )}
  {/each}
  <FilterMore
    open={moreOpen}
    labels={{ more: m.recordsFilterMore(), fewer: m.recordsFilterFewer() }}
    ontoggle={remember}
  />
  {#if filtered}
    <!-- At the row's end, so it stays put as the pills change width. -->
    <Button
      href={go(builds ? { ...NO_FILTERS, q: null } : NO_FILTERS)}
      variant="quiet"
      size="sm"
      icon={RotateCcw}
      class="ms-auto text-fg-muted"
      >{builds ? m.buildsClearFilters() : m.recordsClearFilters()}</Button
    >
  {/if}
{/snippet}

{#if searchLabel}
  <SearchBox
    {...form(["q"])}
    class="basis-full"
    maxlength={1000}
    compact
    label={searchLabel}
    placeholder={searchExample}
    value={url.searchParams.get("q") ?? ""}
    submitLabel={m.navSearch()}
    clearLabel={m.navClearSearch()}
  />
{/if}
{#if criterion}<div class="basis-full">{@render criterion()}</div>{/if}
{#if rows}
  <FilterRows
    toggleLabel={m.recordsFilterToggle({ count: activeCount })}
    open={openingError !== undefined}
  >
    <FilterRow label={m.doorOpeningLabel()} children={openingFilter} />
    <FilterRow label={m.recordsFilterDoorType()}>
      <SegmentedControl label={m.recordsFilterDoorType()} items={doorTypes} />
    </FilterRow>
    <FilterRow label={m.recordsFilterRestrictions()} children={restrictionRow} />
    <FilterRow>
      {@render patternFilter()}
      {@render foldedFilters()}
    </FilterRow>
  </FilterRows>
{:else}
  {#if door}
    {@render openingFilter()}
    {@render filter(
      {
        fields: ["door_type"],
        label: m.recordsFilterDoorType(),
        value:
          filters.doorType === null
            ? m.recordsFilterAny()
            : (doorOrientationLabel(filters.doorType) ?? filters.doorType),
        active: filters.doorType !== null,
        muted: empty.doorType,
      },
      doorTypeFields,
    )}
  {/if}
  {#if kind === "extender"}
    {@render filter(
      {
        fields: ["direction"],
        label: m.recordsFilterDirection(),
        value:
          filters.direction === null
            ? m.recordsFilterAny()
            : (extenderDirectionLabel(filters.direction) ?? filters.direction),
        active: filters.direction !== null,
        muted: empty.direction,
      },
      directionFields,
    )}
  {/if}
  {#if kind !== "flying_machine"}
    {@render patternFilter()}
  {/if}
  {@render restrictionFilter()}
  {@render foldedFilters()}
{/if}
