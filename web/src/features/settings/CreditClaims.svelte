<script lang="ts">
  import Search from "@lucide/svelte/icons/search";
  import { creditedNameRoute } from "@/navigation/accounts";
  import type { ClaimStatus, CreditClaimDetail } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Button from "@/ui/actions/Button.svelte";
  import List from "@/ui/data/List.svelte";
  import ListItem from "@/ui/data/ListItem.svelte";
  import Badge from "@/ui/feedback/Badge.svelte";
  import EmptyState from "@/ui/feedback/EmptyState.svelte";
  import Section from "@/ui/patterns/Section.svelte";

  /** The names the visitor asked to be credited under, with each claim's outcome. */
  type Props = { claims: CreditClaimDetail[]; searchHref: string };
  let { claims, searchHref }: Props = $props();

  const statuses = {
    pending: { tone: "warning", label: m.creatorClaimPending },
    approved: { tone: "success", label: m.creatorClaimApproved },
    rejected: { tone: "danger", label: m.creatorClaimRejected },
  } as const satisfies Record<ClaimStatus, { tone: string; label: () => string }>;

  function claimSummary(claim: CreditClaimDetail): string {
    const count = claim.credits.length;
    const approved = claim.approved_credit_ids.length;
    return claim.status === "approved" && approved < count
      ? m.settingsClaimApprovedSome({ approved, count })
      : m.settingsClaimCredits({ count });
  }
</script>

<Section id="claims" title={m.creatorClaims()} description={m.settingsClaimsDescription()} surface>
  {#if claims.length === 0}
    <EmptyState title={m.creatorClaimsEmpty()} description={m.settingsClaimsEmptyHint()}>
      {#snippet actions()}
        <Button href={searchHref} icon={Search}>{m.settingsClaimsFind()}</Button>
      {/snippet}
    </EmptyState>
  {:else}
    <List label={m.creatorClaims()}>
      {#each claims as claim (claim.id)}
        {@const status = statuses[claim.status]}
        <ListItem title={claim.name} href={creditedNameRoute({ name: claim.name }).href()}>
          {#snippet meta()}{claimSummary(claim)}{/snippet}
          {#snippet trailing()}<Badge tone={status.tone} dot>{status.label()}</Badge>{/snippet}
        </ListItem>
      {/each}
    </List>
  {/if}
</Section>
