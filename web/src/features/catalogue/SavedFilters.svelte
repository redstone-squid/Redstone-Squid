<script lang="ts">
  import Bookmark from "@lucide/svelte/icons/bookmark";
  import type { CatalogueListing, SavedFilterDetail } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import { newSavedFilterRoute, savedFiltersRoute } from "@/navigation/accounts";
  import Menu from "@/ui/overlays/Menu.svelte";
  import type { MenuItem } from "@/ui/overlays/props";
  import type { Edition } from "./records-route";
  import { savedFilterHref, savedQuery } from "./saved-filters";

  /**
   * A menu of the visitor's saved filters for one listing, which also saves the filters in
   * `url`. Shows nothing when there is neither a saved filter nor anything to save.
   */
  type Props = {
    listing: CatalogueListing;
    /** The records listing's edition. */
    edition?: Edition;
    url: URL;
    saved: SavedFilterDetail[];
  };
  let { listing, edition, url, saved }: Props = $props();

  const query = $derived(savedQuery(url, edition));
  const own = $derived(saved.filter((filter) => filter.listing === listing));
  const known = $derived(own.some((filter) => filter.query === query));
  const items = $derived.by(() => {
    const filters: MenuItem[] = own.map((filter) => ({
      label: filter.name,
      description: filter.is_default ? m.savedFiltersDefaultBadge() : undefined,
      href: savedFilterHref(filter),
      current: filter.query === query,
    }));
    const actions: MenuItem[] = [];
    if (query !== null && !known)
      actions.push({
        label: m.savedFiltersSave(),
        href: newSavedFilterRoute.href({ query: { listing, query } }),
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
