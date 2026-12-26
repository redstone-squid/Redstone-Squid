<script lang="ts">
  import OpeningHint from "@/features/catalogue/builds/OpeningHint.svelte";
  import { buildHref } from "@/features/catalogue/builds/presentation";
  import { linkPreview } from "@/features/catalogue/links";
  import type { CreditClaimReview, IdentityProvider } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import { catalogueReference } from "@/locales/openings";
  import Button from "@/ui/actions/Button.svelte";
  import Link from "@/ui/content/Link.svelte";
  import Text from "@/ui/content/Text.svelte";
  import ListItem from "@/ui/data/ListItem.svelte";
  import List from "@/ui/data/List.svelte";
  import CheckField from "@/ui/forms/CheckField.svelte";
  import FieldGroup from "@/ui/forms/FieldGroup.svelte";
  import Layout from "@/ui/layout/Layout.svelte";

  /**
   * Claims on credited names. Each row shows the claimant's linked identities and the credits
   * with a checkbox each, all checked, so approving takes the ones the moderator agrees with.
   * Credits someone else owns move only with "Replace current owners".
   */
  type Props = {
    claims: CreditClaimReview[];
    label: string;
    canApprove: boolean;
    canReject: boolean;
  };
  let { claims, label, canApprove, canReject }: Props = $props();

  const providers: Record<IdentityProvider, () => string> = {
    discord: m.signInProviderDiscord,
    java: m.recordsEditionJava,
    bedrock: m.recordsEditionBedrock,
  };

  /** "Waiting 3 days" since `date`, for items in the review queue. */
  const waitingSince = (date: string): string =>
    m.reviewWaiting({
      days: Math.max(0, Math.floor((Date.now() - Date.parse(date)) / 86_400_000)),
    });
</script>

{#snippet credits(claim: CreditClaimReview)}
  <Layout pattern="stack" gap="xs">
    {#each claim.credits as credit (credit.credit_id)}
      <Link href={buildHref(credit.build_id)} hoverCard={linkPreview.build(credit.build_id)}>
        {#if credit.catalogue_name}<OpeningHint
            title={credit.catalogue_name.inline}
            opening={credit.catalogue_name.opening}
          />{:else}{m.submissionBuildNumber({ id: credit.build_id })}{/if}
      </Link>
    {/each}
  </Layout>
{/snippet}

<List {label}>
  {#each claims as claim (claim.id)}
    {@const claimant = claim.claimant.name ?? m.reportsFormerMember()}
    <ListItem
      title={m.reviewClaimTitle({ claimant, name: claim.name })}
      description={m.reviewClaimCredits({ count: claim.credits.length })}
    >
      <Layout pattern="stack" gap="sm">
        <Text size="sm" tone="muted">{waitingSince(claim.created_at)}</Text>
        <Layout pattern="stack" gap="xs">
          <Text size="sm" weight="semibold">{m.reviewClaimIdentities()}</Text>
          {#each claim.claimant_identities as identity (`${identity.provider}:${identity.subject}`)}
            <Text size="sm">
              {m.reviewClaimIdentity({
                provider: providers[identity.provider](),
                name: identity.display_name ?? identity.subject,
              })}
            </Text>
          {:else}
            <Text size="sm" tone="muted">{m.reviewClaimNoIdentities()}</Text>
          {/each}
        </Layout>
        {#if canApprove || canReject}
          <form method="post">
            <input type="hidden" name="claim_id" value={claim.id} />
            <Layout pattern="stack" gap="sm">
              {#if canApprove}
                <FieldGroup label={m.reviewClaimCreditsLegend()}>
                  {#each claim.credits as credit (credit.credit_id)}
                    <CheckField
                      name="credit_id"
                      value={credit.credit_id}
                      checked
                      label={credit.catalogue_name
                        ? catalogueReference(credit.catalogue_name)
                        : m.submissionBuildNumber({ id: credit.build_id })}
                      hint={credit.owner
                        ? m.reviewClaimOwner({
                            owner: credit.owner.name ?? m.reportsFormerMember(),
                          })
                        : m.reviewClaimUnowned()}
                    />
                  {/each}
                </FieldGroup>
                {#if claim.credits.some((credit) => credit.owner)}
                  <CheckField
                    name="reassign"
                    label={m.reviewClaimReassign()}
                    hint={m.reviewClaimReassignHint()}
                  />
                {/if}
              {:else}
                {@render credits(claim)}
              {/if}
              <Layout pattern="cluster" gap="xs">
                {#if canApprove}
                  <Button
                    type="submit"
                    name="action"
                    value="claim-approve"
                    variant="success"
                    size="sm"
                  >
                    {m.reviewClaimApprove()}
                  </Button>
                {/if}
                {#if canReject}
                  <Button type="submit" name="action" value="claim-reject" size="sm">
                    {m.reviewClaimReject()}
                  </Button>
                {/if}
              </Layout>
            </Layout>
          </form>
        {:else}
          {@render credits(claim)}
        {/if}
      </Layout>
    </ListItem>
  {/each}
</List>
