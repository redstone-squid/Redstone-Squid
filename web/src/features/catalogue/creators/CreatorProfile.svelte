<script lang="ts">
  import { collectionRoute, creatorRoute, settingRoute } from "@/navigation/accounts";
  import Bell from "@lucide/svelte/icons/bell";
  import Blocks from "@lucide/svelte/icons/blocks";
  import Trophy from "@lucide/svelte/icons/trophy";
  import BellOff from "@lucide/svelte/icons/bell-off";
  import EyeOff from "@lucide/svelte/icons/eye-off";
  import Pencil from "@lucide/svelte/icons/pencil";
  import type { ComponentProps, Snippet } from "svelte";
  import type {
    CollectionSummary,
    CreatorStats,
    IdentityProvider,
    PublicAccountDetail,
    PublicBuildSummary,
  } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Button from "@/ui/actions/Button.svelte";
  import SeriesChart from "@/ui/chart/SeriesChart.svelte";
  import Heading from "@/ui/content/Heading.svelte";
  import Link from "@/ui/content/Link.svelte";
  import MetaList from "@/ui/content/MetaList.svelte";
  import Text from "@/ui/content/Text.svelte";
  import Avatar from "@/ui/data/Avatar.svelte";
  import DescriptionList from "@/ui/data/DescriptionList.svelte";
  import EmptyState from "@/ui/feedback/EmptyState.svelte";
  import Notice from "@/ui/feedback/Notice.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import type Pagination from "@/ui/navigation/Pagination.svelte";
  import PageHeader from "@/ui/patterns/PageHeader.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import Disclosure from "@/ui/data/Disclosure.svelte";
  import SplitLayout from "@/ui/patterns/SplitLayout.svelte";
  import CreatorBuilds from "./CreatorBuilds.svelte";
  import CreatorRecords from "./CreatorRecords.svelte";
  import type { BuildsState, BuildView } from "@/features/catalogue/builds/builds-route";
  import { creatorHref, creditedNameHref, linkPreview } from "@/features/catalogue/links";

  /**
   * An account's profile: who they are, counts that jump to the sections, a sidebar of
   * activity and collaborators, the records held, and one page of builds. A hidden profile
   * exposes nothing but its ID, so it renders only the notice saying so.
   *
   * Follow and moderation are POST forms answered by the page. `signInHref` is for anonymous
   * visitors, whose `viewer` is null. `moderation` carries the profile's ETag for staff who
   * may clear it; with `confirming`, the header asks before clearing. `accessHref` is the
   * person's access page, for staff who may open it.
   */
  type Props = {
    url: URL;
    profile: PublicAccountDetail;
    stats: CreatorStats | null;
    builds: { items: PublicBuildSummary[]; total: number } | null;
    /** The kind, filters and order the builds are listed by. */
    state: BuildsState;
    view: BuildView;
    pagination: Omit<ComponentProps<typeof Pagination>, "labels"> | null;
    lastPage?: { page: number; href: string } | null;
    signInHref: string;
    moderation: { etag: string; confirming: boolean } | null;
    accessHref?: string | null;
    publicCollections?: CollectionSummary[] | null;
    /** The Add to collection picker, beside the follow button. */
    collections?: Snippet;
    /** The builds' filter bar, `BuildFilters`. */
    filters?: Snippet;
    /** Astro's slot typing includes the named island children. */
    children?: Snippet;
  };
  // eslint-disable-next-line svelte/no-unused-props -- `children` exists only for Astro's type check.
  let {
    url,
    profile,
    stats,
    builds,
    state,
    view,
    pagination,
    lastPage = null,
    signInHref,
    moderation,
    accessHref = null,
    publicCollections = null,
    collections,
    filters,
  }: Props = $props();

  const nav = $derived(creatorRoute({ id: profile.id }).at(url));
  const name = $derived(profile.name ?? m.creatorUnnamed());
  const viewer = $derived(profile.viewer ?? null);
  const aliases = $derived((profile.aliases ?? []).filter((alias) => alias.name !== name));
  const links = $derived(profile.links ?? []);
  const identities = $derived(
    (profile.identities ?? []).filter((identity) => identity.display_name != null),
  );
  const hasAbout = $derived(
    (profile.bio ?? "") !== "" || links.length > 0 || identities.length > 0 || aliases.length > 0,
  );
  const meta = $derived([
    ...(profile.pronouns == null ? [] : [profile.pronouns]),
    ...(profile.joined_at == null ? [] : [m.creatorJoined({ date: new Date(profile.joined_at) })]),
  ]);
  const years = $derived((stats?.builds_by_year ?? []).toSorted((a, b) => a.year - b.year));

  // Every year from the first to the last, so a quiet year shows as a gap instead of vanishing.
  const yearPoints = $derived.by(() => {
    const counts = new Map(years.map(({ year, count }) => [year, count]));
    const first = years.at(0)?.year ?? 0;
    const span = (years.at(-1)?.year ?? first) - first + 1;
    return Array.from({ length: years.length === 0 ? 0 : span }, (_, index) => ({
      x: String(first + index),
      y: counts.get(first + index) ?? 0,
    }));
  });

  /** First and busiest years, and builds holding records: what the counts above don't say. */
  const activity = $derived.by(() => {
    const records = { term: m.creatorRecordBuilds(), value: String(stats?.record_builds ?? 0) };
    const [first] = years;
    if (first === undefined) return [records];
    // The earliest year wins a tie, as the first to reach that count.
    const busiest = years.reduce((best, year) => (year.count > best.count ? year : best));
    return [
      { term: m.creatorFirstYear(), value: String(first.year) },
      {
        term: m.creatorBusiestYear(),
        value: m.creatorBusiestYearValue({ year: String(busiest.year), count: busiest.count }),
      },
      records,
    ];
  });
  const collaborators = $derived(stats?.collaborators ?? []);
  const providerLabels = {
    discord: m.creatorIdentityDiscord,
    java: m.creatorIdentityJava,
    bedrock: m.creatorIdentityBedrock,
  } satisfies Record<IdentityProvider, () => string>;
</script>

{#snippet avatar()}
  <Avatar src={profile.avatar_url ?? null} {name} size="lg" />
{/snippet}

{#snippet details()}
  {#if meta.length > 0}<MetaList items={meta} />{/if}
{/snippet}

{#snippet actions()}
  {#if viewer?.is_self === true}
    <Button href={settingRoute({ section: "profile" }).href()} variant="primary" icon={Pencil}
      >{m.creatorEditProfile()}</Button
    >
  {:else if !profile.hidden}
    {#if viewer === null}
      <Button href={signInHref} variant="primary" icon={Bell}>{m.creatorFollow()}</Button>
    {:else if viewer.subscription_id === null}
      <form method="post">
        <Button type="submit" name="action" value="follow" variant="primary" icon={Bell}
          >{m.creatorFollow()}</Button
        >
      </form>
    {:else}
      <form method="post">
        <input type="hidden" name="subscription" value={viewer.subscription_id} />
        <Button
          type="submit"
          name="action"
          value="unfollow"
          icon={BellOff}
          aria-pressed="true"
          title={m.creatorUnfollow()}>{m.creatorFollowing()}</Button
        >
      </form>
    {/if}
    {@render collections?.()}
    {#if moderation !== null && !moderation.confirming}
      <Button href={nav.update({ confirm: "clear" })} variant="quiet">{m.creatorClear()}</Button>
    {/if}
  {/if}
  {#if accessHref !== null}
    <Button href={accessHref} variant="quiet">{m.creatorManageAccess()}</Button>
  {/if}
{/snippet}

{#snippet confirmClear()}
  {#if moderation?.confirming === true}
    <Notice tone="danger" role="alert" title={m.creatorClearTitle({ name })}>
      {m.creatorClearDescription()}
      {#snippet actions()}
        <form method="post">
          <input type="hidden" name="etag" value={moderation.etag} />
          <Layout pattern="cluster">
            <Button type="submit" name="action" value="clear" variant="danger"
              >{m.creatorClear()}</Button
            >
            <Button href={nav.update({ confirm: null })} variant="quiet"
              >{m.creatorClearCancel()}</Button
            >
          </Layout>
        </form>
      {/snippet}
    </Notice>
  {/if}
{/snippet}

{#snippet about()}
  <Section title={m.creatorAbout()} surface>
    <Layout pattern="stack" gap="md">
      {#if (profile.bio ?? "") !== ""}
        <Text class="wrap-break-word whitespace-pre-line">{profile.bio}</Text>
      {/if}
      {#if links.length > 0}
        <Layout as="ul" pattern="stack" gap="xs">
          {#each links as link (link.url)}
            <li>
              <Link
                href={link.url}
                variant="standalone"
                rel="nofollow ugc noreferrer"
                externalLabel={m.catalogueExternal()}>{link.label}</Link
              >
            </li>
          {/each}
        </Layout>
      {/if}
      {#if identities.length > 0}
        <Layout pattern="stack" gap="xs">
          <Heading level={3} size="sm">{m.creatorIdentities()}</Heading>
          <Layout as="ul" pattern="stack" gap="2xs">
            {#each identities as identity (`${identity.provider}:${identity.subject}`)}
              <li>
                <Text size="sm"
                  ><span class="text-fg-muted">{providerLabels[identity.provider]()}</span>
                  {identity.display_name}</Text
                >
              </li>
            {/each}
          </Layout>
        </Layout>
      {/if}
      {#if aliases.length > 0}
        <Layout pattern="stack" gap="xs">
          <Heading level={3} size="sm">{m.creatorAlsoCredited()}</Heading>
          <Layout as="ul" pattern="cluster" gap="xs">
            {#each aliases as alias (alias.name)}
              <li>
                <Link
                  href={creditedNameHref(alias.name)}
                  hoverCard={linkPreview.creator({ name: alias.name, account_id: null })}
                  variant="standalone">{alias.name}</Link
                >
              </li>
            {/each}
          </Layout>
        </Layout>
      {/if}
    </Layout>
  </Section>
{/snippet}

{#snippet sidebar()}
  <Layout pattern="stack" gap="lg">
    {#if hasAbout}{@render about()}{/if}
    {#if years.length > 0 || (stats?.record_builds ?? 0) > 0}
      <Section title={m.creatorActivity()} surface>
        <DescriptionList size="sm" items={activity} />
      </Section>
    {/if}
    {#if collaborators.length > 0}
      <Section title={m.creatorCollaborators()} surface>
        <Layout as="ul" pattern="stack" gap="sm">
          {#each collaborators as person (person.account_id ?? person.name)}
            <Layout as="li" pattern="cluster" gap="xs" wrap={false}>
              <Avatar name={person.name} size="sm" />
              <Layout pattern="stack" gap="none">
                <Link
                  href={creatorHref(person)}
                  hoverCard={linkPreview.creator(person)}
                  variant="standalone">{person.name}</Link
                >
                <Text size="sm" tone="muted"
                  >{m.creatorSharedBuilds({ count: person.shared_builds })}</Text
                >
              </Layout>
            </Layout>
          {/each}
        </Layout>
      </Section>
    {/if}
    {#if publicCollections && publicCollections.length > 0}
      <Section title={m.collectionsTitle()} surface>
        <Layout pattern="stack" gap="sm">
          {@render collectionLinks(publicCollections.slice(0, 6))}
          {#if publicCollections.length > 6}
            <Disclosure summary={m.creatorAllCollections({ count: publicCollections.length })}>
              {@render collectionLinks(publicCollections.slice(6))}
            </Disclosure>
          {/if}
        </Layout>
      </Section>
    {/if}
  </Layout>
{/snippet}

{#snippet collectionLinks(items: CollectionSummary[])}
  <Layout as="ul" pattern="stack" gap="sm">
    {#each items as collection (collection.id)}
      <Layout as="li" pattern="stack" gap="none">
        <Link href={collectionRoute({ id: collection.id }).href()} variant="standalone"
          >{collection.title}</Link
        >
        <Text size="sm" tone="muted"
          >{m.collectionEntryCount({ count: collection.entry_count })}</Text
        >
      </Layout>
    {/each}
  </Layout>
{/snippet}

{#snippet chart()}
  <SeriesChart
    title={m.creatorBuildsPerYear()}
    description={m.creatorBuildsPerYearDescription()}
    kind="bar"
    height="sm"
    x={{ type: "band", label: m.creatorYear() }}
    y={{
      label: m.navBuilds(),
      // Counts are whole; hide the axis's in-between ticks.
      format: (count) => (Number.isInteger(count) ? String(count) : ""),
    }}
    series={[{ id: "builds", label: m.navBuilds(), tone: 1, points: yearPoints }]}
    labels={{ showData: m.catalogueShowData() }}
  />
{/snippet}

{#if profile.hidden || stats === null || builds === null || pagination === null}
  <Layout pattern="stack" gap="lg">
    <PageHeader title={m.creatorHidden()} {actions} />
    <EmptyState icon={EyeOff} size="page" title={m.creatorHiddenDetail()} />
  </Layout>
{:else}
  <Layout pattern="stack" gap="xl">
    <PageHeader
      title={name}
      media={avatar}
      meta={meta.length > 0 ? details : undefined}
      {actions}
      notice={moderation?.confirming === true ? confirmClear : undefined}
      related={{
        label: m.creatorRelated(),
        items: [
          {
            label: m.creatorRelatedBuilds({ count: stats.build_count }),
            count: String(stats.build_count),
            href: "#builds",
            icon: Blocks,
          },
          {
            label: m.creatorRelatedRecordBuilds({ count: stats.record_builds }),
            count: String(stats.record_builds),
            href: stats.records.length > 0 ? "#records" : undefined,
            icon: Trophy,
          },
        ],
      }}
    />
    <SplitLayout side="end" sidebarLabel={m.creatorDetails({ name })} {sidebar}>
      <Layout pattern="stack" gap="xl">
        <CreatorRecords {stats} />
        <CreatorBuilds
          {url}
          {name}
          {state}
          listing={builds}
          {view}
          {pagination}
          {lastPage}
          {filters}
          lead={years.length > 1 ? chart : undefined}
        />
      </Layout>
    </SplitLayout>
  </Layout>
{/if}
