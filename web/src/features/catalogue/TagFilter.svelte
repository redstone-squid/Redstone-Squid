<script lang="ts">
  import type { TagCount } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Disclosure from "@/ui/data/Disclosure.svelte";
  import Combobox from "@/ui/forms/Combobox.svelte";
  import FilterPanel from "@/ui/patterns/FilterPanel.svelte";
  import { recordsRoute } from "./records-route";

  /**
   * Narrows the records listing to categories with every chosen tag. Each tag shows how many
   * listed categories carry it. Before hydration the tags are a native multiple select.
   */
  type Props = {
    url: URL;
    /** Slugs of the chosen tags. */
    tags: string[];
    counts: TagCount[];
  };
  let { url, tags, counts }: Props = $props();

  const form = $derived(recordsRoute.at(url).form(["tag"], { page: null }));
  const options = $derived(
    counts.map((tag) => ({
      value: tag.slug,
      label: m.recordsTagChoice({ name: tag.name, count: tag.categories }),
    })),
  );
</script>

<Disclosure summary={m.recordsTagsFilter()}>
  <FilterPanel
    action={form.action}
    hidden={form.hidden}
    resetHref={form.resetHref}
    title={m.recordsTagsTitle()}
    applyLabel={m.recordsTagsApply()}
    resetLabel={m.recordsTagsReset()}
  >
    <Combobox
      name="tag"
      label={m.recordsTags()}
      multiple
      {options}
      value={tags}
      labels={{
        toggle: m.recordsTagsShow(),
        noResults: m.recordsTagsNone(),
        loading: m.recordsTagsLoading(),
        error: m.recordsTagsError(),
        remove: (tag) => m.recordsRemoveTag({ tag }),
      }}
    />
  </FilterPanel>
</Disclosure>
