<script lang="ts">
  import Search from "@lucide/svelte/icons/search";
  import { creditedNameRoute, requestsRoute } from "@/navigation/accounts";
  import type { CreditedNameCount, CreditClaimDetail } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Button from "@/ui/actions/Button.svelte";
  import List from "@/ui/data/List.svelte";
  import ListItem from "@/ui/data/ListItem.svelte";
  import Badge from "@/ui/feedback/Badge.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Section from "@/ui/patterns/Section.svelte";

  type Props = {
    claims: CreditClaimDetail[];
    names: CreditedNameCount[];
    more: boolean;
    searchHref: string;
  };
  let { claims, names, more, searchHref }: Props = $props();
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
<Section id="claims" title={m.creatorClaims()} description={m.settingsClaimsDescription()}>
  <Layout pattern="stack" gap="md">
    {#if claims.length}
      <List label={m.creatorClaims()}>
        {#each claims as claim (claim.id)}
          <ListItem title={claim.name} href={creditedNameRoute({ name: claim.name }).href()}>
            {#snippet meta()}{m.settingsClaimCredits({ count: claim.credits.length })}{/snippet}
            {#snippet trailing()}<Badge tone="warning" dot>{m.creatorClaimPending()}</Badge
              >{/snippet}
          </ListItem>
        {/each}
      </List>
    {:else}
      <p>{m.requestsNoPending()} {m.settingsClaimsEmptyHint()}</p>
    {/if}
    <Layout pattern="cluster">
      <Button href={searchHref} icon={Search}>{m.settingsClaimsFind()}</Button>
      {#if more}<Button href={requestsRoute.href({ query: { tab: "claims", status: "active" } })}
          >{m.requestsAllActive()}</Button
        >{/if}
      <Button href={requestsRoute.href({ query: { tab: "claims" } })}
        >{m.requestsPastClaims()}</Button
      >
    </Layout>
  </Layout>
</Section>
