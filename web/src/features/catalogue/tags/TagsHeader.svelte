<script lang="ts">
  import * as m from "@/locales/messages.gen";
  import { DOOR_RULES_URL, patternsRoute, restrictionsRoute, tagsRoute } from "@/navigation/tags";
  import Link from "@/ui/content/Link.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Tabs from "@/ui/navigation/Tabs.svelte";
  import PageHeader from "@/ui/patterns/PageHeader.svelte";
  import SearchBox from "@/ui/patterns/SearchBox.svelte";

  /**
   * The top of the patterns, restrictions and community tags listings: the title, tabs between
   * the three, and a filter that submits `q` to the current listing.
   */
  type Props = {
    current: "patterns" | "restrictions" | "tags";
    title: string;
    description: string;
    q: string;
  };
  let { current, title, description, q }: Props = $props();

  const listings = $derived([
    ["patterns", m.tagsPatterns(), patternsRoute],
    ["restrictions", m.tagsRestrictions(), restrictionsRoute],
    ["tags", m.tagsCommunity(), tagsRoute],
  ] as const);
  const action = $derived(listings.find(([id]) => id === current)?.[2].href() ?? "");
</script>

<Layout pattern="stack" gap="md">
  <PageHeader {title} {description}>
    {#snippet actions()}
      <Link href={DOOR_RULES_URL} variant="standalone" externalLabel={m.catalogueExternal()}
        >{m.tagsDoorRules()}</Link
      >
    {/snippet}
  </PageHeader>
  <Tabs
    label={m.tagsListings()}
    items={listings.map(([id, label, route]) => ({
      label,
      href: route.href(),
      current: id === current,
    }))}
  />
  <SearchBox
    {action}
    value={q}
    label={m.tagsFilter()}
    submitLabel={m.tagsFilterSubmit()}
    clearLabel={m.tagsFilterClear()}
  />
</Layout>
