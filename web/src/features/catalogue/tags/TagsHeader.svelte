<script lang="ts">
  import * as m from "@/locales/messages.gen";
  import { DOOR_RULES_URL, patternsRoute, restrictionsRoute, tagsRoute } from "@/navigation/tags";
  import Link from "@/ui/content/Link.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import PageHeader from "@/ui/patterns/PageHeader.svelte";
  import SearchBox from "@/ui/patterns/SearchBox.svelte";
  import RulesTabs from "./RulesTabs.svelte";

  /**
   * The top of the patterns, restrictions and community tags listings: the title, the rules
   * tabs, and a filter that submits `q` to the current listing.
   */
  type Props = {
    current: "patterns" | "restrictions" | "tags";
    title: string;
    description: string;
    q: string;
  };
  let { current, title, description, q }: Props = $props();

  const listings = { patterns: patternsRoute, restrictions: restrictionsRoute, tags: tagsRoute };
</script>

<Layout pattern="stack" gap="md">
  <PageHeader {title} {description}>
    {#snippet actions()}
      <Link href={DOOR_RULES_URL} variant="standalone" externalLabel={m.catalogueExternal()}
        >{m.tagsDoorRules()}</Link
      >
    {/snippet}
  </PageHeader>
  <RulesTabs {current} />
  <SearchBox
    action={listings[current].href()}
    value={q}
    label={m.tagsFilter()}
    submitLabel={m.tagsFilterSubmit()}
    clearLabel={m.tagsFilterClear()}
  />
</Layout>
