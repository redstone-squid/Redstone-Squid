<script lang="ts">
  import type { Snippet } from "svelte";
  import type { BuildKind, RecordCategoryChoices, TagCount } from "@/generated/types.gen";
  import { formatList } from "@/locales/format";
  import * as m from "@/locales/messages.gen";
  import { doorOrientationLabel, restrictionTypeLabel } from "@/locales/vocabulary.gen";
  import Link from "@/ui/content/Link.svelte";
  import Text from "@/ui/content/Text.svelte";
  import ChoiceGroup from "@/ui/forms/ChoiceGroup.svelte";
  import Combobox from "@/ui/forms/Combobox.svelte";
  import type { ComboboxOption } from "@/ui/forms/field";
  import RangeField from "@/ui/forms/RangeField.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import SegmentedControl from "@/ui/navigation/SegmentedControl.svelte";
  import FilterButton from "@/ui/patterns/FilterButton.svelte";
  import FilterPanel from "@/ui/patterns/FilterPanel.svelte";
  import { ANY_DOOR_SIZE, doorSizeLabel, isAnyDoorSize } from "./door-size";
  import DoorSizeFilter from "./DoorSizeFilter.svelte";
  import {
    DOOR_TYPES,
    hasFilters,
    NO_FILTERS,
    recordsRoute,
    type RecordsState,
  } from "./records-route";

  /**
   * The records listing's filters, one pill per question: opening and door type for doors,
   * then pattern, restrictions and creator. Tags, build size and speed wait under "More
   * filters" and join the row once set. Each pill's panel is a GET form, so a visitor changes
   * as much as they like for one page load. Build size and speed show disabled until the API
   * filters them (api-gaps item 94).
   */
  type Props = { url: URL; state: RecordsState; choices: RecordCategoryChoices };
  let { url, state, choices }: Props = $props();

  const nav = $derived(recordsRoute(state.edition).at(url));
  // Changing what is listed starts again from the first page.
  const go = (changes: Parameters<typeof nav.update>[0]) => nav.update({ ...changes, page: null });
  const form = (fields: Parameters<typeof nav.form>[0]) => nav.form(fields, { page: null });

  const byRole = (role: TagCount["role"]) => choices.tags.filter((tag) => tag.role === role);
  const patterns = $derived(byRole("pattern"));
  const restrictions = $derived(byRole("restriction"));
  const otherTags = $derived(byRole("showcase"));
  // Chosen tags by name; a tag no listed category carries keeps its slug.
  const names = $derived(new Map(choices.tags.map((tag) => [tag.slug, tag.name])));
  const named = (slugs: string[], many: (count: number) => string) =>
    slugs.length > 2
      ? many(slugs.length)
      : formatList(slugs.map((slug) => names.get(slug) ?? slug));
  const options = (tags: TagCount[]): ComboboxOption[] =>
    tags.map((tag) => ({
      value: tag.slug,
      label: tag.name,
      description: [
        tag.restriction_type === null ? undefined : restrictionTypeLabel(tag.restriction_type),
        m.recordsCategoryCount({ count: tag.categories }),
      ]
        .filter((part) => part !== undefined)
        .join(" · "),
    }));

  const door = $derived(state.kind === "door");
  const creator = $derived(choices.creators.find(({ id }) => id === state.creator));
  const orientations = $derived(Object.keys(choices.door_orientations));
  const shown = $derived({
    opening: door && (choices.door_sizes.length > 0 || !isAnyDoorSize(state.size)),
    doorType: door && (orientations.length > 1 || state.doorType !== null),
    pattern: patterns.length > 1 || state.patterns.length > 0,
    restrictions: restrictions.length > 0 || state.unrestricted || state.restrictions.length > 0,
    creator: choices.creators.length > 1 || state.creator !== null,
    tags: state.tags.length > 0,
  });
  const speedLabels = {
    door: [m.recordsFilterOpeningTime, m.recordsFilterClosingTime],
    entrance: [m.recordsFilterOpeningTime, m.recordsFilterClosingTime],
    extender: [m.recordsFilterExtensionTime, m.recordsFilterRetractionTime],
    utility: [],
  } satisfies Record<BuildKind, (() => string)[]>;
  const bound = (name: string, label: string) => ({ name, value: "", label });
  const comboboxLabels = {
    toggle: m.recordsFilterShowChoices(),
    noResults: m.recordsFilterNoChoices(),
    loading: m.recordsFilterLoading(),
    error: m.recordsFilterError(),
    remove: (name: string) => m.recordsRemoveTag({ tag: name }),
  };
</script>

{#snippet panel(fields: Parameters<typeof form>[0], title: string, children: Snippet)}
  {@const destination = form(fields)}
  <FilterPanel
    action={destination.action}
    hidden={destination.hidden}
    resetHref={destination.resetHref}
    {title}
    applyLabel={m.recordsFilterApply()}
    resetLabel={m.recordsFilterReset()}
    {children}
  />
{/snippet}

{#snippet doorTypeFields()}
  <ChoiceGroup
    name="door_type"
    label={m.recordsFilterDoorType()}
    labelVisibility="hidden"
    value={state.doorType ?? ""}
    options={[
      { value: "", label: m.recordsFilterAny() },
      ...DOOR_TYPES.map((type) => ({
        value: type,
        label: doorOrientationLabel(type) ?? type,
        description: m.recordsCategoryCount({ count: choices.door_orientations[type] ?? 0 }),
      })),
    ]}
  />
{/snippet}

{#snippet patternFields()}
  <SegmentedControl
    mode="radio"
    label={m.recordsFilterPatternMatch()}
    name="pattern_match"
    value={state.patternMatch === "all" ? "all" : ""}
    items={[
      { value: "", label: m.recordsFilterMatchAny() },
      { value: "all", label: m.recordsFilterMatchAll() },
    ]}
  />
  <Combobox
    name="pattern"
    label={m.recordsFilterPattern()}
    multiple
    options={options(patterns)}
    value={state.patterns}
    labels={comboboxLabels}
  />
{/snippet}

{#snippet restrictionFields()}
  <SegmentedControl
    mode="radio"
    label={m.recordsFilterRestrictions()}
    name="restrictions"
    value={state.unrestricted ? "none" : ""}
    items={[
      { value: "", label: m.recordsFilterAny() },
      { value: "none", label: m.recordsFilterUnrestricted() },
    ]}
  />
  {#if restrictions.length > 0}
    <Combobox
      name="restriction"
      label={m.recordsFilterRequiredRestrictions()}
      hint={m.recordsFilterRequiredRestrictionsHint()}
      multiple
      options={options(restrictions)}
      value={state.restrictions}
      labels={comboboxLabels}
    />
  {/if}
{/snippet}

{#snippet creatorFields()}
  <Combobox
    name="creator"
    label={m.recordsFilterCreator()}
    hint={m.recordsFilterCreatorHint()}
    options={choices.creators.map((choice) => ({
      value: String(choice.id),
      label: choice.name,
      description: m.recordsCategoryCount({ count: choice.categories }),
    }))}
    value={state.creator === null ? "" : String(state.creator)}
    labels={comboboxLabels}
  />
{/snippet}

{#snippet tagPanel()}
  {#snippet fields()}
    <Combobox
      name="tag"
      label={m.recordsTags()}
      multiple
      options={options(otherTags)}
      value={state.tags}
      labels={comboboxLabels}
    />
  {/snippet}
  {@render panel(["tag"], m.recordsTagsTitle(), fields)}
{/snippet}

<Layout pattern="cluster" gap="xs" align="center">
  {#if shown.opening}
    <FilterButton
      label={m.recordsFilterOpening()}
      value={doorSizeLabel(state.size)}
      active={!isAnyDoorSize(state.size)}
      clearHref={go(ANY_DOOR_SIZE)}
      labels={{ clear: m.recordsFilterClear({ filter: m.recordsFilterOpening() }) }}
      wide
    >
      <DoorSizeFilter {url} size={state.size} counts={choices.door_sizes} />
    </FilterButton>
  {/if}
  {#if shown.doorType}
    <FilterButton
      label={m.recordsFilterDoorType()}
      value={state.doorType === null
        ? m.recordsFilterAny()
        : (doorOrientationLabel(state.doorType) ?? state.doorType)}
      active={state.doorType !== null}
      clearHref={go({ door_type: null })}
      labels={{ clear: m.recordsFilterClear({ filter: m.recordsFilterDoorType() }) }}
    >
      {@render panel(["door_type"], m.recordsFilterDoorType(), doorTypeFields)}
    </FilterButton>
  {/if}
  {#if shown.pattern}
    <FilterButton
      label={m.recordsFilterPattern()}
      value={state.patterns.length === 0
        ? m.recordsFilterAny()
        : named(state.patterns, (count) => m.recordsFilterPatternCount({ count }))}
      active={state.patterns.length > 0}
      clearHref={go({ pattern: null, pattern_match: null })}
      labels={{ clear: m.recordsFilterClear({ filter: m.recordsFilterPattern() }) }}
    >
      {@render panel(["pattern", "pattern_match"], m.recordsFilterPattern(), patternFields)}
    </FilterButton>
  {/if}
  {#if shown.restrictions}
    <FilterButton
      label={m.recordsFilterRestrictions()}
      value={state.unrestricted
        ? m.recordsFilterUnrestricted()
        : state.restrictions.length === 0
          ? m.recordsFilterAny()
          : named(state.restrictions, (count) => m.recordsFilterRestrictionCount({ count }))}
      active={state.unrestricted || state.restrictions.length > 0}
      clearHref={go({ restrictions: null, restriction: null })}
      labels={{ clear: m.recordsFilterClear({ filter: m.recordsFilterRestrictions() }) }}
    >
      {@render panel(
        ["restrictions", "restriction"],
        m.recordsFilterRestrictions(),
        restrictionFields,
      )}
    </FilterButton>
  {/if}
  {#if shown.creator}
    <FilterButton
      label={m.recordsFilterCreator()}
      value={state.creator === null
        ? m.recordsFilterAny()
        : (creator?.name ?? m.recordsFilterUnknownCreator())}
      active={state.creator !== null}
      clearHref={go({ creator: null })}
      labels={{ clear: m.recordsFilterClear({ filter: m.recordsFilterCreator() }) }}
    >
      {@render panel(["creator"], m.recordsFilterCreator(), creatorFields)}
    </FilterButton>
  {/if}
  {#if shown.tags}
    <FilterButton
      label={m.recordsTags()}
      value={named(state.tags, (count) => m.recordsFilterTagCount({ count }))}
      active
      clearHref={go({ tag: null })}
      labels={{ clear: m.recordsFilterClear({ filter: m.recordsTags() }) }}
    >
      {@render tagPanel()}
    </FilterButton>
  {/if}
  <FilterButton label={m.recordsFilterMore()} wide>
    <Layout pattern="stack" gap="lg">
      {#if !shown.tags && otherTags.length > 0}
        {@render tagPanel()}
      {/if}
      <Layout pattern="stack" gap="sm">
        <Text size="sm" tone="muted">{m.recordsFilterComingSoon()}</Text>
        <RangeField
          label={m.recordsFilterBuildWidth()}
          min={bound("min_build_width", m.recordsFilterMinimum())}
          max={bound("max_build_width", m.recordsFilterMaximum())}
          separator={m.doorSizeTo()}
          unit={m.doorSizeBlocks()}
          disabled
        />
        <RangeField
          label={m.recordsFilterBuildHeight()}
          min={bound("min_build_height", m.recordsFilterMinimum())}
          max={bound("max_build_height", m.recordsFilterMaximum())}
          separator={m.doorSizeTo()}
          unit={m.doorSizeBlocks()}
          disabled
        />
        <RangeField
          label={m.recordsFilterBuildDepth()}
          min={bound("min_build_depth", m.recordsFilterMinimum())}
          max={bound("max_build_depth", m.recordsFilterMaximum())}
          separator={m.doorSizeTo()}
          unit={m.doorSizeBlocks()}
          disabled
        />
        <RangeField
          label={m.recordsFilterVolume()}
          min={bound("min_volume", m.recordsFilterMinimum())}
          max={bound("max_volume", m.recordsFilterMaximum())}
          separator={m.doorSizeTo()}
          unit={m.doorSizeBlocks()}
          disabled
        />
        {#each speedLabels[state.kind] as speed (speed)}
          <RangeField
            label={speed()}
            min={bound("min_time", m.recordsFilterMinimum())}
            max={bound("max_time", m.recordsFilterMaximum())}
            separator={m.doorSizeTo()}
            unit={m.recordsFilterTicks()}
            disabled
          />
        {/each}
      </Layout>
    </Layout>
  </FilterButton>
  {#if hasFilters(state)}
    <Link href={go(NO_FILTERS)} variant="standalone">{m.recordsClearFilters()}</Link>
  {/if}
</Layout>
