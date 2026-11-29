<script lang="ts">
  import UserCheck from "@lucide/svelte/icons/user-check";
  import type { ComponentProps } from "svelte";
  import type { CreditedNameSummary, PublicBuildSummary } from "@/generated/types.gen";
  import { localizePath } from "@/locales/locale";
  import * as m from "@/locales/messages.gen";
  import Button from "@/ui/actions/Button.svelte";
  import Link from "@/ui/content/Link.svelte";
  import MetaList from "@/ui/content/MetaList.svelte";
  import Avatar from "@/ui/data/Avatar.svelte";
  import Notice from "@/ui/feedback/Notice.svelte";
  import CheckField from "@/ui/forms/CheckField.svelte";
  import FieldGroup from "@/ui/forms/FieldGroup.svelte";
  import FormActions from "@/ui/forms/FormActions.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import type Pagination from "@/ui/navigation/Pagination.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import CreatorPage from "./CreatorPage.svelte";
  import { creatorRoute, type CreatorView } from "./creator-route";
  import { creditRoleLabel } from "./presentation";

  /**
   * The builds credited under a name that no single account owns, and the way to claim them.
   * Accounts are followed, not names, so there is no follow.
   *
   * "Is this you?" stays while credits remain that nobody owns or has asked for. It opens
   * `claim`, the checklist of those credits, which posts to the page; anonymous visitors get
   * `signInHref` instead. `claimError` explains a checklist sent back unchanged.
   */
  type Props = {
    url: URL;
    summary: CreditedNameSummary;
    builds: { items: PublicBuildSummary[] };
    view: CreatorView;
    pagination: Omit<ComponentProps<typeof Pagination>, "labels">;
    signInHref: string;
    claiming: boolean;
    claimError: string | null;
  };
  let { url, summary, builds, view, pagination, signInHref, claiming, claimError }: Props =
    $props();

  const nav = $derived(creatorRoute.at(url));
  const pending = $derived(new Set(summary.viewer?.pending_credit_ids ?? []));
  const claimable = $derived(
    summary.unlinked_credits.filter((credit) => !pending.has(credit.credit_id)),
  );
</script>

{#snippet avatar()}
  <Avatar name={summary.name} size="lg" />
{/snippet}

{#snippet meta()}
  <MetaList items={[m.creditedNameKind()]} />
{/snippet}

{#snippet actions()}
  {#if claimable.length > 0 && !claiming}
    <Button
      href={summary.viewer === null ? signInHref : `${nav.update({ claim: "1" })}#claim`}
      variant="primary"
      icon={UserCheck}>{m.creditedNameClaim()}</Button
    >
  {/if}
{/snippet}

{#snippet notice()}
  <Notice tone="info" role="status" title={m.creditedNamePending({ count: pending.size })}>
    {m.creditedNamePendingDetail()}
    <Link href={localizePath("/settings/credits")}>{m.creatorClaims()}</Link>
  </Notice>
{/snippet}

{#snippet claimForm()}
  <Section
    id="claim"
    title={m.creatorClaimTitle()}
    description={m.creatorClaimDescription()}
    surface
  >
    <form method="post">
      <Layout pattern="stack" gap="md">
        <FieldGroup
          label={m.creatorClaimSelect()}
          labelVisibility="hidden"
          error={claimError ?? undefined}
        >
          {#each summary.unlinked_credits as credit (credit.credit_id)}
            <CheckField
              name="credit"
              value={credit.credit_id}
              label={credit.build.catalogue_name.inline}
              hint={pending.has(credit.credit_id)
                ? m.creatorClaimPending()
                : creditRoleLabel(credit.role)}
              checked={pending.has(credit.credit_id)}
              disabled={pending.has(credit.credit_id)}
            />
          {/each}
        </FieldGroup>
        <FormActions>
          {#snippet primary()}
            <Button type="submit" name="action" value="claim" variant="primary"
              >{m.creatorClaimSubmit()}</Button
            >
          {/snippet}
          {#snippet secondary()}
            <Button href={nav.update({ claim: null })} variant="quiet"
              >{m.creditedNameClaimCancel()}</Button
            >
          {/snippet}
        </FormActions>
      </Layout>
    </form>
  </Section>
{/snippet}

<CreatorPage
  {url}
  name={summary.name}
  stats={summary.stats}
  {builds}
  {view}
  {pagination}
  media={avatar}
  {meta}
  {actions}
  notice={pending.size > 0 ? notice : undefined}
  intro={claiming && summary.unlinked_credits.length > 0 ? claimForm : undefined}
/>
