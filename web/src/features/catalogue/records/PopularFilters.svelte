<script lang="ts">
  import * as m from "@/locales/messages.gen";
  import { doorOrientationLabel } from "@/locales/vocabulary.gen";
  import FilterTags from "@/ui/patterns/FilterTags.svelte";
  import { popularRestrictions } from "@/features/catalogue/filters/restriction-names";
  import { recordsRoute, restrictionQuery, type RecordsState } from "./records-route";

  /**
   * The door restrictions people look for most, each a link that adds it to the filters or
   * takes it off again.
   */
  type Props = { url: URL; filters: RecordsState };
  let { url, filters }: Props = $props();

  const nav = $derived(recordsRoute(filters.edition).at(url));
  const names = $derived(popularRestrictions());
  const restriction = (slug: string) => {
    const on = filters.restrictions.includes(slug);
    const restrictions = on
      ? filters.restrictions.filter((other) => other !== slug)
      : [...filters.restrictions, slug];
    return {
      label: names.get(slug) ?? slug,
      current: on,
      href: nav.update({ ...restrictionQuery({ ...filters, restrictions }, filters), page: null }),
    };
  };
  const trapdoor = $derived(filters.doorType === "Trapdoor");
  const tags = $derived([
    ...["full-seamless", "no-slime-blocks", "no-observers", "dentless"].map(restriction),
    {
      label: doorOrientationLabel("Trapdoor") ?? "Trapdoor",
      current: trapdoor,
      href: nav.update({ door_type: trapdoor ? null : "Trapdoor", page: null }),
    },
    ...["full-floor-hipster", "expandable"].map(restriction),
  ]);
</script>

<FilterTags label={m.recordsPopular()} items={tags} />
