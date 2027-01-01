<script lang="ts">
  import { partition } from "es-toolkit";
  import type { RecordFilterOption } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import { restrictionTypeLabel } from "@/locales/vocabulary.gen";
  import FilterRow from "@/ui/patterns/FilterRow.svelte";
  import FilterTags from "@/ui/patterns/FilterTags.svelte";
  import FilterPill from "./FilterPill.svelte";
  import type { ListingFilters } from "./listing-filters.svelte";
  import {
    DEFAULT_RESTRICTIONS,
    popularRestrictionKinds,
    popularRestrictions,
    RESTRICTION_TYPES,
  } from "@/features/catalogue/filters/restriction-names";
  import RestrictionFields from "./RestrictionFields.svelte";

  /**
   * The restrictions of one kind of build: a menu for each type it can have, then the `popular`
   * ones, by slug, a click away. A menu for another type appears only while the address picks
   * from it.
   */
  type Props = {
    bar: ListingFilters;
    types: readonly NonNullable<RecordFilterOption["restriction_type"]>[];
    popular: readonly string[];
  };
  let { bar, types, popular }: Props = $props();
  const { restrictions, restrictionMatch } = $derived(bar.chosen);

  // A less common restriction has no known type until the choices load.
  const typeOf = $derived(
    new Map([
      ...DEFAULT_RESTRICTIONS.map((slug) => [slug, "miscellaneous"] as const),
      ...popularRestrictionKinds,
      ...bar.choices.restrictions.map((option) => [option.value, option.restriction_type] as const),
    ]),
  );
  const menus = $derived.by(() => {
    const exact = restrictionMatch === "exact";
    const common = new Set([...DEFAULT_RESTRICTIONS, ...popularRestrictions().keys(), ...popular]);
    return [...RESTRICTION_TYPES, null].flatMap((type) => {
      const inMenu = (slug: string) => (typeOf.get(slug) ?? null) === type;
      const [chosen, others] = partition(restrictions, inMenu);
      if (chosen.length === 0 && (type === null || !types.includes(type))) return [];
      const list = bar.choices.restrictions.filter(({ value }) => inMenu(value));
      // Location and direction are the only miscellaneous restrictions, so that menu is named
      // after them and holds the restrictions the page assumes.
      const location = type === "miscellaneous";
      const usual =
        location &&
        bar.assumed.length > 0 &&
        chosen.length === bar.assumed.length &&
        bar.assumed.every((slug) => chosen.includes(slug));
      const unrestricted = chosen.length === 0 && exact;
      const [first, rest] = partition(
        bar.options(list, chosen, { counted: !exact }).map((option) => ({
          ...option,
          label: bar.names.get(option.value) ?? option.label,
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
            : unrestricted
              ? m.recordsFilterNone()
              : bar.named(chosen, (count) => m.recordsFilterRestrictionCount({ count }), {
                  match: restrictionMatch,
                }),
          active: !usual && (chosen.length > 0 || (location && exact)),
          empty: bar.exhausted(list),
          clearHref:
            location && exact && bar.assumed.length === 0
              ? bar.go({ restriction: others, restriction_match: null })
              : bar.withRestrictions(location && exact ? [...bar.assumed, ...others] : others),
        },
      ];
    });
  });
  const shortcuts = $derived(
    popular.map((slug) => {
      const current = restrictions.includes(slug);
      return {
        label: bar.names.get(slug) ?? slug,
        current,
        href: bar.withRestrictions(
          current ? restrictions.filter((other) => other !== slug) : [...restrictions, slug],
        ),
      };
    }),
  );
</script>

<FilterRow label={m.recordsFilterRestrictions()}>
  {#each menus as menu (menu.type)}
    <FilterPill
      {bar}
      fields={["restriction", "restriction_match"]}
      kept={menu.others.map((slug) => ["restriction", slug])}
      shape="box"
      label={menu.label}
      value={menu.value}
      active={menu.active}
      muted={menu.empty && menu.chosen.length === 0}
      clearHref={menu.clearHref}
    >
      <RestrictionFields
        {bar}
        label={menu.label}
        options={menu.options}
        value={menu.chosen}
        empty={menu.empty}
      />
    </FilterPill>
  {/each}
  <FilterTags label={m.recordsPopular()} items={shortcuts} />
</FilterRow>
