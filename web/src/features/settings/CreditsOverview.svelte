<script lang="ts">
  import type { ComponentProps } from "svelte";
  import Hammer from "@lucide/svelte/icons/hammer";
  import Search from "@lucide/svelte/icons/search";
  import { creditedNameRoute } from "@/navigation/accounts";
  import type { ClaimStatus, CreditClaimDetail, CreditRole } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import { creditRoleLabel } from "@/locales/vocabulary.gen";
  import Button from "@/ui/actions/Button.svelte";
  import List from "@/ui/data/List.svelte";
  import ListItem from "@/ui/data/ListItem.svelte";
  import Badge from "@/ui/feedback/Badge.svelte";
  import EmptyState from "@/ui/feedback/EmptyState.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Pagination from "@/ui/navigation/Pagination.svelte";
  import Section from "@/ui/patterns/Section.svelte";

  /**
   * The builds credited to the account, a page at a time, and the names the visitor asked to
   * be credited under, with each claim's outcome.
   */
  type Props = {
    builds: { id: number; name: string; href: string; roles: string[] }[];
    pagination: Omit<ComponentProps<typeof Pagination>, "labels">;
    claims: CreditClaimDetail[];
    searchHref: string;
  };
  let { builds, pagination, claims, searchHref }: Props = $props();

  const ROLES = ["creator", "designer", "layout", "contributor"] as const satisfies CreditRole[];
  const roleText = (roles: string[]) =>
    roles
      .flatMap((role) =>
        ROLES.some((known) => known === role) ? [creditRoleLabel(role as CreditRole)] : [],
      )
      .join(" · ");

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

<Layout pattern="stack" gap="xl">
  <Section
    id="builds"
    title={m.settingsCreditedBuilds()}
    description={m.settingsCreditedBuildsDescription()}
  >
    {#if builds.length === 0}
      <EmptyState icon={Hammer} title={m.settingsCreditedBuildsEmpty()} />
    {:else}
      <List label={m.settingsCreditedBuilds()}>
        {#each builds as build (build.id)}
          <ListItem title={build.name} href={build.href} density="compact">
            {#snippet meta()}{roleText(build.roles)}{/snippet}
          </ListItem>
        {/each}
      </List>
      <Pagination
        {...pagination}
        labels={{ nav: m.navPagination(), previous: m.commonPrevious(), next: m.commonNext() }}
      />
    {/if}
  </Section>
  <Section id="claims" title={m.creatorClaims()} description={m.settingsClaimsDescription()}>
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
</Layout>
