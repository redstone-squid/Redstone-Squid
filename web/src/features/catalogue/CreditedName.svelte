<script lang="ts">
  import UserCheck from "@lucide/svelte/icons/user-check";
  import type { ComponentProps } from "svelte";
  import type { CreditedNameSummary, PublicBuildSummary } from "@/generated/types.gen";
  import { localizePath } from "@/locales/locale";
  import * as m from "@/locales/messages.gen";
  import Button from "@/ui/actions/Button.svelte";
  import Link from "@/ui/content/Link.svelte";
  import MetaList from "@/ui/content/MetaList.svelte";
  import Text from "@/ui/content/Text.svelte";
  import Avatar from "@/ui/data/Avatar.svelte";
  import Notice from "@/ui/feedback/Notice.svelte";
  import FormActions from "@/ui/forms/FormActions.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import type Pagination from "@/ui/navigation/Pagination.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import CreatorPage from "./CreatorPage.svelte";
  import { creatorRoute, type CreatorView } from "./creator-route";

  /**
   * A name on builds that no single creator owns: either nobody has claimed it yet, or it is
   * shared, and the page lists the creators credited under it. Names aren't followed, so
   * there is no follow.
   *
   * "Is this you?" stays while credits remain that nobody owns or the viewer has asked for.
   * With `claiming`, a confirmation posts the claim for the whole name; anonymous visitors get
   * `signInHref` instead.
   */
  type Props = {
    url: URL;
    summary: CreditedNameSummary;
    builds: { items: PublicBuildSummary[] };
    view: CreatorView;
    pagination: Omit<ComponentProps<typeof Pagination>, "labels">;
    signInHref: string;
    claiming: boolean;
  };
  let { url, summary, builds, view, pagination, signInHref, claiming }: Props = $props();

  const nav = $derived(creatorRoute.at(url));
  const pending = $derived(new Set(summary.viewer?.pending_credit_ids ?? []));
  const claimable = $derived(
    summary.unlinked_credits.filter((credit) => !pending.has(credit.credit_id)),
  );
  const unownedBuilds = $derived(
    new Set(summary.unlinked_credits.map((credit) => credit.build.id)).size,
  );
  const ownerHref = (owner: CreditedNameSummary["owners"][number]) =>
    `${localizePath(`/creators/${owner.account_id}`)}?${new URLSearchParams({ name: summary.name })}#builds`;
</script>

{#snippet avatar()}
  <Avatar name={summary.name} size="lg" />
{/snippet}

{#snippet meta()}
  <MetaList
    items={[
      summary.owners.length === 0 && unownedBuilds > 0
        ? m.creditedNameUnclaimed()
        : m.creditedNameKind(),
    ]}
  />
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
  <Notice tone="info" role="status" title={m.creditedNamePending()}>
    {m.creditedNamePendingDetail()}
    <Link href={localizePath("/settings/credits")}>{m.creatorClaims()}</Link>
  </Notice>
{/snippet}

{#snippet intro()}
  {#if claiming && claimable.length > 0}
    <Section
      id="claim"
      title={m.creatorClaimTitle({ name: summary.name })}
      description={m.creatorClaimDescription({ name: summary.name })}
      surface
    >
      <form method="post">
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
      </form>
    </Section>
  {/if}
  {#if summary.owners.length > 0}
    <Section title={m.creditedNameOwners({ name: summary.name })} surface>
      <Layout pattern="stack" gap="sm">
        <Layout as="ul" pattern="stack" gap="sm">
          {#each summary.owners as owner (owner.account_id)}
            <Layout as="li" pattern="cluster" gap="xs" wrap={false}>
              <Avatar src={owner.avatar_url} name={owner.name} size="sm" />
              <Layout pattern="stack" gap="none">
                <Link href={ownerHref(owner)} variant="standalone">{owner.name}</Link>
                <Text size="sm" tone="muted"
                  >{m.creditedNameOwnerBuilds({ count: owner.build_count })}</Text
                >
              </Layout>
            </Layout>
          {/each}
        </Layout>
        {#if unownedBuilds > 0}
          <Text size="sm" tone="muted">{m.creditedNameUnowned({ count: unownedBuilds })}</Text>
        {/if}
      </Layout>
    </Section>
  {/if}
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
  intro={(claiming && claimable.length > 0) || summary.owners.length > 0 ? intro : undefined}
/>
