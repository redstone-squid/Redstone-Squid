<script lang="ts">
  import type { Snippet } from "svelte";
  import type { RecordCategoryChoices, TagCount } from "@/generated/types.gen";
  import { formatList } from "@/locales/format";
  import * as m from "@/locales/messages.gen";
  import { doorOrientationLabel, restrictionTypeLabel } from "@/locales/vocabulary.gen";
  import Link from "@/ui/content/Link.svelte";
  import ChoiceGroup from "@/ui/forms/ChoiceGroup.svelte";
  import type { ChoiceOption } from "@/ui/forms/field";
  import SegmentedControl from "@/ui/navigation/SegmentedControl.svelte";
  import FilterBar from "@/ui/patterns/FilterBar.svelte";
  import FilterButton from "@/ui/patterns/FilterButton.svelte";
  import FilterPanel from "@/ui/patterns/FilterPanel.svelte";
  import OpeningFilter from "./OpeningFilter.svelte";
  import {
    DOOR_TYPES,
    hasFilters,
    NO_FILTERS,
    readRecordsState,
    recordsRoute,
    type RecordsState,
  } from "./records-route";

  /**
   * The records listing's filters: for doors, the opening on a row of its own, then one pill
   * per question: door type for doors, pattern, restrictions, creator and tags. Each choice says how many builds it would
   * list, and a choice that lists nothing is left out. Hydrated, the `FilterBar` applies each
   * change in place and hands back the new choices.
   */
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

  const byRole = (role: TagCount["role"]) => choices.tags.filter((tag) => tag.role === role);
  const patterns = $derived(byRole("pattern"));
  const restrictions = $derived(byRole("restriction"));
  const otherTags = $derived(byRole("showcase"));
  // Chosen tags by name; a tag no listed record carries keeps its slug.
  const names = $derived(new Map(choices.tags.map((tag) => [tag.slug, tag.name])));
  const named = (slugs: string[], many: (count: number) => string) =>
    slugs.length > 2
      ? many(slugs.length)
      : formatList(slugs.map((slug) => names.get(slug) ?? slug));
  const builds = (count: number) => m.recordsBuildCount({ count });
  const tagOptions = (tags: TagCount[]): ChoiceOption[] =>
    tags.map((tag) => ({
      value: tag.slug,
      label: tag.name,
      description: [
        tag.restriction_type === null ? undefined : restrictionTypeLabel(tag.restriction_type),
        builds(tag.builds),
      ]
        .filter((part) => part !== undefined)
        .join(" · "),
    }));
  const search = $derived({ label: m.recordsFilterSearch(), empty: m.recordsFilterNoChoices() });

  const door = $derived(filters.kind === "door");
  const creator = $derived(choices.creators.find(({ id }) => id === filters.creator));
  const doorTypes = $derived(
    DOOR_TYPES.filter((type) => type in choices.door_orientations || type === filters.doorType),
  );
  const shown = $derived({
    opening: door,
    doorType: door && (doorTypes.length > 1 || filters.doorType !== null),
    pattern: patterns.length > 1 || filters.patterns.length > 0,
    restrictions:
      restrictions.length > 0 || filters.unrestricted || filters.restrictions.length > 0,
    creator: choices.creators.length > 1 || filters.creator !== null,
    tags: otherTags.length > 0 || filters.tags.length > 0,
  });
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
        description: builds(choices.door_orientations[type]?.builds ?? 0),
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
  <ChoiceGroup
    type="checkbox"
    name="pattern"
    label={m.recordsFilterPattern()}
    labelVisibility="hidden"
    options={tagOptions(patterns)}
    value={filters.patterns}
    {search}
  />
{/snippet}

{#snippet restrictionFields()}
  <SegmentedControl
    mode="radio"
    label={m.recordsFilterRestrictions()}
    name="restrictions"
    value={filters.unrestricted ? "none" : ""}
    items={[any, { value: "none", label: m.recordsFilterUnrestricted() }]}
  />
  {#if restrictions.length > 0}
    <ChoiceGroup
      type="checkbox"
      name="restriction"
      label={m.recordsFilterRequiredRestrictions()}
      help={{
        text: m.recordsFilterRequiredRestrictionsHint(),
        label: m.commonAbout({ subject: m.recordsFilterRequiredRestrictions() }),
      }}
      options={tagOptions(restrictions)}
      value={filters.restrictions}
      {search}
    />
  {/if}
{/snippet}

{#snippet creatorFields()}
  <ChoiceGroup
    name="creator"
    label={m.recordsFilterCreator()}
    help={{
      text: m.recordsFilterCreatorHint(),
      label: m.commonAbout({ subject: m.recordsFilterCreator() }),
    }}
    options={[
      any,
      ...choices.creators.map((choice) => ({
        value: String(choice.id),
        label: choice.name,
        description: builds(choice.builds),
      })),
    ]}
    value={filters.creator === null ? "" : String(filters.creator)}
    {search}
  />
{/snippet}

{#snippet tagFields()}
  <ChoiceGroup
    type="checkbox"
    name="tag"
    label={m.recordsTags()}
    labelVisibility="hidden"
    options={tagOptions(otherTags)}
    value={filters.tags}
    {search}
  />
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
  {#if shown.opening}
    <OpeningFilter
      opening={filters.opening}
      choices={choices.openings}
      error={openingError}
      form={form(["opening"])}
      href={(opening) => go({ opening })}
    />
  {/if}
  {#if shown.doorType}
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
  {#if shown.pattern}
    <FilterButton
      label={m.recordsFilterPattern()}
      value={filters.patterns.length === 0
        ? m.recordsFilterAny()
        : named(filters.patterns, (count) => m.recordsFilterPatternCount({ count }))}
      active={filters.patterns.length > 0}
      clearHref={go({ pattern: null, pattern_match: null })}
      labels={{ clear: m.recordsFilterClear({ filter: m.recordsFilterPattern() }) }}
    >
      {@render panel(["pattern", "pattern_match"], m.recordsFilterPattern(), patternFields)}
    </FilterButton>
  {/if}
  {#if shown.restrictions}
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
      value={filters.creator === null
        ? m.recordsFilterAny()
        : (creator?.name ?? m.recordsFilterUnknownCreator())}
      active={filters.creator !== null}
      clearHref={go({ creator: null })}
      labels={{ clear: m.recordsFilterClear({ filter: m.recordsFilterCreator() }) }}
    >
      {@render panel(["creator"], m.recordsFilterCreator(), creatorFields)}
    </FilterButton>
  {/if}
  {#if shown.tags}
    <FilterButton
      label={m.recordsTags()}
      value={filters.tags.length === 0
        ? m.recordsFilterAny()
        : named(filters.tags, (count) => m.recordsFilterTagCount({ count }))}
      active={filters.tags.length > 0}
      clearHref={go({ tag: null })}
      labels={{ clear: m.recordsFilterClear({ filter: m.recordsTags() }) }}
    >
      {@render panel(["tag"], m.recordsTagsTitle(), tagFields)}
    </FilterButton>
  {/if}
  {#if hasFilters(filters)}
    <Link href={go(NO_FILTERS)} variant="standalone">{m.recordsClearFilters()}</Link>
  {/if}
</FilterBar>
