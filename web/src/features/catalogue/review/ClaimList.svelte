<script lang="ts">
  import { buildHref, waitingSince } from "@/features/catalogue/presentation";
  import type { CreditClaimReview, IdentityProvider } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Button from "@/ui/actions/Button.svelte";
  import Link from "@/ui/content/Link.svelte";
  import Text from "@/ui/content/Text.svelte";
  import Disclosure from "@/ui/data/Disclosure.svelte";
  import ListItem from "@/ui/data/ListItem.svelte";
  import List from "@/ui/data/List.svelte";
  import CheckField from "@/ui/forms/CheckField.svelte";
  import FieldGroup from "@/ui/forms/FieldGroup.svelte";
  import Layout from "@/ui/layout/Layout.svelte";

  /**
   * Claims on credited names. Each row opens into the claimant's linked identities, the
   * evidence, and the credits with a checkbox each, all checked, so approving takes the ones
   * the moderator agrees with. Credits someone else owns move only with "Replace current
   * owners". Rejecting asks again.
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
</script>

<List {label}>
  {#each claims as claim (claim.id)}
    {@const claimant = claim.claimant.display_name ?? m.reportsFormerMember()}
    <ListItem
      title={m.reviewClaimTitle({ claimant, name: claim.name })}
      description={m.reviewClaimCredits({ count: claim.credits.length })}
    >
      <Layout pattern="stack" gap="sm">
        <Text size="sm" tone="muted">{waitingSince(claim.created_at)}</Text>
        <Disclosure summary={m.reviewClaimOpen()}>
          <Layout pattern="stack" gap="md">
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
            {#if canApprove}
              <form method="post">
                <input type="hidden" name="claim_id" value={claim.id} />
                <Layout pattern="stack" gap="sm">
                  <FieldGroup label={m.reviewClaimCreditsLegend()}>
                    {#each claim.credits as credit (credit.credit_id)}
                      <CheckField
                        name="credit_id"
                        value={credit.credit_id}
                        checked
                        label={credit.catalogue_name?.inline ??
                          m.submissionBuildNumber({ id: credit.build_id })}
                        hint={credit.owner
                          ? m.reviewClaimOwner({
                              owner: credit.owner.display_name ?? m.reportsFormerMember(),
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
                  <Layout pattern="cluster" gap="xs">
                    <Button
                      type="submit"
                      name="action"
                      value="claim-approve"
                      variant="primary"
                      size="sm"
                    >
                      {m.reviewClaimApprove()}
                    </Button>
                  </Layout>
                </Layout>
              </form>
            {:else}
              <Layout pattern="stack" gap="xs">
                {#each claim.credits as credit (credit.credit_id)}
                  <Link href={buildHref(credit.build_id)}>
                    {credit.catalogue_name?.inline ??
                      m.submissionBuildNumber({ id: credit.build_id })}
                  </Link>
                {/each}
              </Layout>
            {/if}
            {#if canReject}
              <Disclosure summary={m.reviewClaimReject()}>
                <form method="post">
                  <input type="hidden" name="claim_id" value={claim.id} />
                  <Layout pattern="stack" gap="sm">
                    <Text size="sm">{m.reviewClaimRejectHint()}</Text>
                    <Layout pattern="cluster" gap="xs">
                      <Button
                        type="submit"
                        name="action"
                        value="claim-reject"
                        variant="danger"
                        size="sm"
                      >
                        {m.reviewClaimReject()}
                      </Button>
                    </Layout>
                  </Layout>
                </form>
              </Disclosure>
            {/if}
          </Layout>
        </Disclosure>
      </Layout>
    </ListItem>
  {/each}
</List>
