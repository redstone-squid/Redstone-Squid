<script lang="ts">
  import * as m from "@/locales/messages.gen";
  import { formatList } from "@/locales/format";
  import Link from "@/ui/content/Link.svelte";
  import ChoiceGroup from "@/ui/forms/ChoiceGroup.svelte";
  import FilterBar from "@/ui/patterns/FilterBar.svelte";
  import FilterButton from "@/ui/patterns/FilterButton.svelte";
  import FilterPanel from "@/ui/patterns/FilterPanel.svelte";
  import { buildsRoute, readBuildsState } from "./builds-route";
  import { ANY_DOOR_SIZE, doorSizeLabel, isAnyDoorSize } from "./door-size";
  import DoorSizeFilter from "./DoorSizeFilter.svelte";

  /**
   * The builds page's filters, as on the records page: door openings, and the tags a tag page
   * sent the visitor with. The other filters wait for the builds listing to take them and
   * count their choices (api-gaps item 82).
   */
  type Props = {
    url: URL;
    /** Names of the chosen tags by slug; a tag missing here shows its slug. */
    tagNames: Record<string, string>;
  };
  let props: Props = $props();

  // The bar keeps its own address and tag names, since swapping the results doesn't reload it.
  // svelte-ignore state_referenced_locally
  let url = $state(props.url);
  // svelte-ignore state_referenced_locally
  let tagNames = $state(props.tagNames);
  const filters = $derived(readBuildsState(url.searchParams));

  const nav = $derived(buildsRoute.at(url));
  // Changing what is listed starts again from the first page.
  const go = (changes: Parameters<typeof nav.update>[0]) => nav.update({ ...changes, page: null });
  const tagForm = $derived(nav.form(["tag"], { page: null }));
  const named = (slug: string) => tagNames[slug] ?? slug;
</script>

<FilterBar
  name="builds"
  data={tagNames}
  onswap={(next, data) => {
    url = next;
    tagNames = data;
  }}
>
  {#if filters.kind === "door"}
    <FilterButton
      label={m.buildsOpening()}
      value={doorSizeLabel(filters.size)}
      active={!isAnyDoorSize(filters.size)}
      clearHref={go(ANY_DOOR_SIZE)}
      labels={{ clear: m.buildsRemoveFilter({ filter: m.buildsOpening() }) }}
      wide
    >
      <DoorSizeFilter {url} size={filters.size} counts={[]} />
    </FilterButton>
  {/if}
  {#if filters.tags.length > 0}
    <FilterButton
      label={m.buildsTags()}
      value={formatList(filters.tags.map(named))}
      active
      clearHref={go({ tag: null })}
      labels={{ clear: m.buildsRemoveFilter({ filter: m.buildsTags() }) }}
    >
      <FilterPanel
        action={tagForm.action}
        hidden={tagForm.hidden}
        title={m.buildsTags()}
        applyLabel={m.buildsApply()}
      >
        <ChoiceGroup
          type="checkbox"
          name="tag"
          label={m.buildsTags()}
          labelVisibility="hidden"
          options={filters.tags.map((slug) => ({ value: slug, label: named(slug) }))}
          value={filters.tags}
        />
      </FilterPanel>
    </FilterButton>
  {/if}
  {#if !isAnyDoorSize(filters.size) || filters.tags.length > 0}
    <Link href={go({ ...ANY_DOOR_SIZE, tag: null })} variant="standalone"
      >{m.buildsClearFilters()}</Link
    >
  {/if}
</FilterBar>
