<script lang="ts">
  import Bookmark from "@lucide/svelte/icons/bookmark";
  import type { SavedFilterDetail } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import { newSavedFilterRoute, savedFiltersRoute } from "@/navigation/accounts";
  import Menu from "@/ui/overlays/Menu.svelte";
  import type { MenuItem } from "@/ui/overlays/props";
  import { isUnfiltered, listingHref, type ListingFilter } from "./saved-filters";

  /**
   * A menu of the visitor's saved filters for the listing `current` filters, which also saves
   * `current`. Shows nothing when there is neither a saved filter nor anything to save.
   */
  type Props = { current: ListingFilter; saved: SavedFilterDetail[] };
  let { current, saved }: Props = $props();

  const here = $derived(listingHref(current));
  const own = $derived(
    saved
      .filter(({ filter }) => filter.listing === current.listing)
      .map((each) => ({ ...each, href: listingHref(each.filter) })),
  );
  const items = $derived.by(() => {
    const filters: MenuItem[] = own.map((each) => ({
      label: each.name,
      description: each.is_default ? m.savedFiltersDefaultBadge() : undefined,
      href: each.href,
      current: each.href === here,
    }));
    const actions: MenuItem[] = [];
    if (!isUnfiltered(current) && !own.some(({ href }) => href === here))
      actions.push({
        label: m.savedFiltersSave(),
        href: newSavedFilterRoute.href({ query: { return: here } }),
        formDialog: true,
      });
    if (own.length > 0)
      actions.push({ label: m.savedFiltersManage(), href: savedFiltersRoute.href() });
    return filters.length === 0
      ? actions
      : [...filters, { kind: "separator" as const }, ...actions];
  });
</script>

{#if items.length > 0}
  <Menu
    nojs
    label={m.savedFilters()}
    trigger={{ label: m.savedFilters(), icon: Bookmark, size: "sm" }}
    {items}
  />
{/if}
