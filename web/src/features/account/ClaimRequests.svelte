<script lang="ts">
  import { requestsRoute } from "@/navigation/accounts";
  import { buildHref } from "@/features/catalogue/presentation";
  import type { CreditClaimDetail } from "@/generated/types.gen";
  import { statusLabel, statusTone } from "@/features/submissions/status";
  import * as m from "@/locales/messages.gen";
  import List from "@/ui/data/List.svelte";
  import ListItem from "@/ui/data/ListItem.svelte";
  import Badge from "@/ui/feedback/Badge.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Link from "@/ui/content/Link.svelte";
  let { claims }: { claims: CreditClaimDetail[] } = $props();
</script>

<List label={m.creatorClaims()}>
  {#each claims as claim (claim.id)}
    <ListItem
      title={claim.name}
      href={requestsRoute.href({
        query: {
          tab: "claims",
          claim: claim.id,
          view: claim.status === "pending" ? "active" : undefined,
        },
      })}
      description={claim.resolved_at
        ? m.reviewDecidedOn({ date: claim.resolved_at })
        : m.submissionSubmittedOn({ date: claim.created_at })}
    >
      {#snippet meta()}
        <Badge tone={statusTone(claim.status)}>{statusLabel(claim.status)}</Badge>
        {#if claim.status === "approved"}{m.settingsClaimApprovedSome({
            approved: claim.approved_credit_ids.length,
            count: claim.credits.length,
          })}{/if}
      {/snippet}
      <Layout pattern="cluster" gap="sm">
        {#each claim.credits as credit (credit.credit_id)}
          <Link href={buildHref(credit.build_id)}
            >{m.submissionBuildNumber({ id: credit.build_id })}
            {#if claim.status === "approved"}{claim.approved_credit_ids.includes(credit.credit_id)
                ? m.creatorClaimApproved()
                : m.creatorClaimRejected()}{/if}</Link
          >
        {/each}
      </Layout>
    </ListItem>
  {/each}
</List>
