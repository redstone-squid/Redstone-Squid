<script lang="ts">
  import { sortBy } from "es-toolkit";
  import * as m from "@/locales/messages.gen";
  import FilterPill from "./FilterPill.svelte";
  import type { ListingFilters } from "./listing-filters.svelte";
  import {
    RESTRICTION_TYPES,
    popularRestrictions,
  } from "@/features/catalogue/filters/restriction-names";
  import RestrictionFields from "./RestrictionFields.svelte";

  /** Every restriction in one pill, for a listing of all kinds of build. */
  type Props = { bar: ListingFilters };
  let { bar }: Props = $props();
  const { restrictions, restrictionMatch } = $derived(bar.chosen);
  const empty = $derived(bar.exhausted(bar.choices.restrictions));

  // Restrictions are listed by kind, broadest first, so related ones sit together.
  const listed = $derived(
    bar.options(
      sortBy(bar.choices.restrictions, [
        ({ restriction_type: type }) =>
          type == null ? RESTRICTION_TYPES.length : RESTRICTION_TYPES.indexOf(type),
      ]),
      restrictions,
      { counted: restrictionMatch !== "exact" },
    ),
  );
  // Records list what they assume and what people pick most before the rest.
  const options = $derived.by(() => {
    if (bar.builds) return listed;
    const popular = popularRestrictions();
    const under = (group: string, slugs: readonly string[]) =>
      slugs.flatMap((slug) => {
        const option = listed.find(({ value }) => value === slug);
        return option === undefined
          ? []
          : [{ ...option, label: bar.names.get(slug) ?? option.label, group }];
      });
    return [
      ...under(m.recordsFilterDefaults(), bar.assumed),
      ...under(m.recordsPopular(), popular.keys().toArray()),
      ...listed.filter(({ value }) => !bar.assumed.includes(value) && !popular.has(value)),
    ];
  });
  // The pill abbreviates the records page's defaults, so it has room for what was picked.
  const text = $derived.by(() => {
    if (restrictions.length === 0 && restrictionMatch === "exact")
      return m.recordsFilterUnrestricted();
    const many = (count: number) => m.recordsFilterRestrictionCount({ count });
    if (
      bar.assumed.length === 0 ||
      restrictionMatch === "any" ||
      !bar.assumed.every((slug) => restrictions.includes(slug))
    )
      return bar.named(restrictions, many, { match: restrictionMatch });
    const unsaid = restrictions.filter((slug) => !bar.assumed.includes(slug));
    return unsaid.length === 0
      ? m.recordsFilterDefaultsShort()
      : m.recordsFilterWithDefaults({ restrictions: bar.named(unsaid, many) });
  });
</script>

<FilterPill
  {bar}
  fields={["restriction", "restriction_match"]}
  label={m.recordsFilterRestrictions()}
  value={text}
  active={bar.restricted}
  muted={empty}
>
  <RestrictionFields
    {bar}
    label={m.recordsFilterRestrictions()}
    {options}
    value={restrictions}
    {empty}
  />
</FilterPill>
