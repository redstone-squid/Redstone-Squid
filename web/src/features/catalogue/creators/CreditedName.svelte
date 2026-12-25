<script lang="ts">
  import { creditedNameRoute, settingRoute, UNATTRIBUTED } from "@/navigation/accounts";
  import UserCheck from "@lucide/svelte/icons/user-check";
  import type { ComponentProps, Snippet } from "svelte";
  import type { CreditedNameSummary, PublicBuildSummary } from "@/generated/types.gen";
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
  import SegmentedControl from "@/ui/navigation/SegmentedControl.svelte";
  import PageHeader from "@/ui/patterns/PageHeader.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import CreatorBuilds from "./CreatorBuilds.svelte";
  import CreatorRecords from "./CreatorRecords.svelte";
  import type { BuildsState, BuildView } from "@/features/catalogue/builds/builds-route";
  import { creatorHref, linkPreview } from "@/features/catalogue/links";

  /**
   * The builds credited under a name and whose they are. A name is a label, not a person: it
   * may belong to nobody, to one creator, or to several, so the page has no avatar or
   * activity and its owners filter the builds instead (`owner`).
   *
   * Credits owned by hidden profiles count as having no public profile, so no filter groups
   * the builds one hidden person owns. "Ask to be credited" stays while credits remain that
   * nobody owns or the viewer has asked for; a moderator picks which of them are the
   * viewer's. With `claiming`, a confirmation sends the request; anonymous visitors get
   * `signInHref` instead.
   */
  type Props = {
    url: URL;
    summary: CreditedNameSummary;
    builds: { items: PublicBuildSummary[]; total: number };
    /** The kind, filters and order the builds are listed by. */
    state: BuildsState;
    owner: string | null;
    view: BuildView;
    pagination: Omit<ComponentProps<typeof Pagination>, "labels">;
    lastPage?: { page: number; href: string } | null;
    signInHref: string;
    claiming: boolean;
    /** The builds' filter bar, `BuildFilters`. */
    filters?: Snippet;
    /** Astro's slot typing includes the named island child. */
    children?: Snippet;
  };
  // eslint-disable-next-line svelte/no-unused-props -- `children` exists only for Astro's type check.
  let {
    url,
    summary,
    builds,
    state,
    owner,
    view,
    pagination,
    lastPage = null,
    signInHref,
    claiming,
    filters,
  }: Props = $props();

  const nav = $derived(creditedNameRoute({ name: summary.name }).at(url));
  const pending = $derived(new Set(summary.viewer?.pending_credit_ids ?? []));
  const claimable = $derived(
    summary.unlinked_credits.filter((credit) => !pending.has(credit.credit_id)),
  );
  const claimableBuilds = $derived(new Set(claimable.map((credit) => credit.build.id)).size);
  const [soleOwner] = $derived(
    summary.owners.length === 1 && summary.unattributed_builds === 0 ? summary.owners : [],
  );
  const selected = $derived(summary.owners.find((candidate) => candidate.account_id === owner));
  const ownerHref = (value: string | null) => nav.update({ owner: value, page: null });
</script>

{#snippet meta()}
  <MetaList
    items={[
      m.creditedNameKind(),
      m.creditedNameBuilds({ count: summary.stats.build_count, name: summary.name }),
    ]}
  />
{/snippet}

{#snippet actions()}
  {#if claimable.length > 0 && !claiming}
    <Button
      href={summary.viewer === null ? signInHref : nav.update({ claim: "1" }, "claim")}
      variant="primary"
      icon={UserCheck}>{m.creditedNameClaim()}</Button
    >
  {/if}
{/snippet}

{#snippet notice()}
  <Notice tone="info" role="status" title={m.creditedNamePending()}>
    {m.creditedNamePendingDetail()}
    <Link href={settingRoute({ section: "profile" }).href({ fragment: "claims" })}
      >{m.creatorClaims()}</Link
    >
  </Notice>
{/snippet}

{#snippet owners()}
  <!-- Its links keep the other filters, so it is swapped with them. -->
  <div data-swap="credit-owners">{@render ownerFilter()}</div>
{/snippet}

{#snippet ownerFilter()}
  {#if summary.owners.length === 0}
    <Text tone="muted">{m.creditedNameNoOwner()}</Text>
  {:else if soleOwner !== undefined}
    <Layout pattern="cluster" gap="xs">
      <Avatar src={soleOwner.avatar_url} name={soleOwner.name} size="sm" />
      <Text
        ><Link
          href={creatorHref(soleOwner)}
          hoverCard={linkPreview.creator(soleOwner)}
          variant="standalone">{soleOwner.name}</Link
        >
        <span class="text-fg-muted">{m.creditedNameSoleOwner({ name: summary.name })}</span></Text
      >
    </Layout>
  {:else}
    <Layout pattern="stack" gap="sm">
      <SegmentedControl
        label={m.creditedNameFilter()}
        items={[
          {
            label: m.creditedNameFilterOption({
              label: m.creditedNameFilterAll(),
              count: summary.stats.build_count,
            }),
            href: ownerHref(null),
            current: owner === null,
          },
          ...summary.owners.map((candidate) => ({
            label: m.creditedNameFilterOption({
              label: candidate.name,
              count: candidate.build_count,
            }),
            href: ownerHref(candidate.account_id),
            current: owner === candidate.account_id,
          })),
          ...(summary.unattributed_builds > 0
            ? [
                {
                  label: m.creditedNameFilterOption({
                    label: m.creditedNameUnattributed(),
                    count: summary.unattributed_builds,
                  }),
                  href: ownerHref(UNATTRIBUTED),
                  current: owner === UNATTRIBUTED,
                },
              ]
            : []),
        ]}
      />
      {#if selected !== undefined}
        <Link
          href={creatorHref(selected)}
          hoverCard={linkPreview.creator(selected)}
          variant="standalone">{m.creditedNameOwnerProfile({ name: selected.name })}</Link
        >
      {/if}
    </Layout>
  {/if}
{/snippet}

<Layout pattern="stack" gap="xl">
  <PageHeader
    title={summary.name}
    {meta}
    {actions}
    notice={pending.size > 0 ? notice : undefined}
  />
  {#if claiming && claimable.length > 0}
    <Section
      id="claim"
      title={m.creditedNameRequestTitle({ name: summary.name })}
      description={m.creditedNameRequestDescription({
        name: summary.name,
        count: claimableBuilds,
      })}
      surface
    >
      <form method="post">
        <FormActions>
          {#snippet primary()}
            <Button type="submit" name="action" value="claim" variant="primary"
              >{m.creditedNameRequestSubmit()}</Button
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
  {#if summary.stats.records.length > 0}
    <CreatorRecords stats={summary.stats} />
  {/if}
  <CreatorBuilds
    {url}
    name={summary.name}
    {state}
    listing={builds}
    {view}
    {pagination}
    {lastPage}
    {filters}
    {owners}
  />
</Layout>
