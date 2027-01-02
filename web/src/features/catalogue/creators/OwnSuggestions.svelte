<script lang="ts">
  import Search from "@lucide/svelte/icons/search";
  import SuggestionRequests from "./SuggestionRequests.svelte";
  import { creditedNameRoute, requestsRoute } from "@/navigation/accounts";
  import type { CreatorSuggestionDetail, CreditedNameCount } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Button from "@/ui/actions/Button.svelte";
  import List from "@/ui/data/List.svelte";
  import ListItem from "@/ui/data/ListItem.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Section from "@/ui/patterns/Section.svelte";

  /** The names builds credit the visitor under, and what they have suggested about anyone. */
  type Props = {
    suggestions: CreatorSuggestionDetail[];
    names: CreditedNameCount[];
    more: boolean;
    searchHref: string;
  };
  let { suggestions, names, more, searchHref }: Props = $props();
</script>

{#if names.length}
  <Section title={m.requestsCreditedNames()}>
    <List label={m.requestsCreditedNames()}>
      {#each names as alias (alias.name)}
        <ListItem
          title={alias.name}
          href={creditedNameRoute({ name: alias.name }).href()}
          density="compact"
        >
          {#snippet meta()}{m.creatorPreviewBuilds({ count: alias.build_count ?? 0 })}{/snippet}
        </ListItem>
      {/each}
    </List>
  </Section>
{/if}
<Section id="suggestions" title={m.personRequests()}>
  <Layout pattern="stack" gap="md">
    {#if suggestions.length}
      <SuggestionRequests {suggestions} />
    {:else}
      <p>{m.personRequestsNone()}</p>
    {/if}
    <Layout pattern="cluster">
      <Button href={searchHref} icon={Search}>{m.settingsClaimsFind()}</Button>
      {#if more}<Button href={requestsRoute.href({ query: { tab: "people", status: "active" } })}
          >{m.requestsAllActive()}</Button
        >{/if}
      <Button href={requestsRoute.href({ query: { tab: "people" } })}
        >{m.personRequestsPast()}</Button
      >
    </Layout>
  </Layout>
</Section>
