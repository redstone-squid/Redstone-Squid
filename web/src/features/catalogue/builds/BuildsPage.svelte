<script lang="ts">
  import type { ComponentProps, Snippet } from "svelte";
  import type { SavedFilterDetail } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Layout from "@/ui/layout/Layout.svelte";
  import PageHeader from "@/ui/patterns/PageHeader.svelte";
  import BuildBrowser from "./BuildBrowser.svelte";
  import OtherCatalogues from "@/features/catalogue/OtherCatalogues.svelte";
  import SavedFilters from "@/features/catalogue/filters/SavedFilters.svelte";
  import { buildsFilter } from "@/features/catalogue/filters/saved-filters";

  /**
   * The builds page: every build, in a `BuildBrowser`. The page passes `BuildFilters` as
   * `filters` and `BuildScopePicker` as `scope`, so only they hydrate.
   */
  type Props = Pick<
    ComponentProps<typeof BuildBrowser>,
    "url" | "state" | "listing" | "pagination" | "lastPage"
  > & {
    /** The visitor's saved filters; null or omitted when signed out. */
    saved?: SavedFilterDetail[] | null;
    /** The edition and version picker, beside the title. */
    scope?: Snippet;
    filters?: Snippet;
    /** Astro's slot typing includes the two named island children. */
    children?: Snippet;
  };
  // eslint-disable-next-line svelte/no-unused-props -- `children` exists only for Astro's type check.
  let { url, state, listing, pagination, lastPage, saved, scope, filters }: Props = $props();
</script>

<!-- data-swap marks what depends on the address, so the filters can update it in place. -->
<Layout pattern="stack" gap="lg">
  <div data-swap="builds-header">
    <PageHeader title={m.buildsTitle()}>
      {#snippet actions()}
        {#if saved}<SavedFilters current={buildsFilter(state)} {saved} />{/if}
        {@render scope?.()}
      {/snippet}
    </PageHeader>
  </div>
  <BuildBrowser {url} {state} {listing} {pagination} {lastPage} {filters} />
  <OtherCatalogues />
</Layout>
