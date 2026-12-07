<script lang="ts">
  import type { OpeningChoice } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import { formatList } from "@/locales/format";
  import Link from "@/ui/content/Link.svelte";
  import ChoiceGroup from "@/ui/forms/ChoiceGroup.svelte";
  import FilterBar from "@/ui/patterns/FilterBar.svelte";
  import FilterButton from "@/ui/patterns/FilterButton.svelte";
  import FilterPanel from "@/ui/patterns/FilterPanel.svelte";
  import { buildsRoute, readBuildsState } from "./builds-route";
  import OpeningFilter from "./OpeningFilter.svelte";

  /**
   * The builds page's filters, as on the records page: the door opening on a row of its own,
   * and the tags a tag page sent the visitor with. The tags pill shows only those tags, so it
   * appears only when some are chosen; the other filters wait for the API to offer choices
   * (api-gaps item 82).
   */
  type Props = {
    url: URL;
    /** Names of the chosen tags by slug; a tag missing here shows its slug. */
    tagNames: Record<string, string>;
    /** Suggested door openings; empty unless the page lists doors. */
    openings: OpeningChoice[];
    /** Why the API rejected the opening expression; the listing then ignores it. */
    openingError?: string;
  };
  let props: Props = $props();

  // The bar keeps its own address and data, since swapping the results doesn't reload it.
  // svelte-ignore state_referenced_locally
  let url = $state(props.url);
  // svelte-ignore state_referenced_locally
  let data = $state({
    tagNames: props.tagNames,
    openings: props.openings,
    openingError: props.openingError,
  });
  const filters = $derived(readBuildsState(url.searchParams));

  const nav = $derived(buildsRoute.at(url));
  // Changing what is listed starts again from the first page.
  const go = (changes: Parameters<typeof nav.update>[0]) => nav.update({ ...changes, page: null });
  const tagForm = $derived(nav.form(["tag"], { page: null }));
  const named = (slug: string) => data.tagNames[slug] ?? slug;
</script>

<FilterBar
  name="builds"
  {data}
  onswap={(next, swapped) => {
    url = next;
    data = swapped;
  }}
>
  {#if filters.kind === "door"}
    <OpeningFilter
      opening={filters.opening}
      choices={data.openings}
      error={data.openingError}
      form={nav.form(["opening"], { page: null })}
      href={(opening) => go({ opening })}
    />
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
  {#if filters.opening !== "" || filters.tags.length > 0}
    <Link href={go({ opening: null, tag: null })} variant="standalone"
      >{m.buildsClearFilters()}</Link
    >
  {/if}
</FilterBar>
