<script lang="ts">
  import Bell from "@lucide/svelte/icons/bell";
  import BellOff from "@lucide/svelte/icons/bell-off";
  import Blocks from "@lucide/svelte/icons/blocks";
  import EyeOff from "@lucide/svelte/icons/eye-off";
  import History from "@lucide/svelte/icons/history";
  import LayoutGrid from "@lucide/svelte/icons/layout-grid";
  import Pencil from "@lucide/svelte/icons/pencil";
  import Table from "@lucide/svelte/icons/table";
  import Trophy from "@lucide/svelte/icons/trophy";
  import type { ComponentProps } from "svelte";
  import type {
    CreatorStats,
    IdentityProvider,
    PublicAccountDetail,
    PublicBuildSummary,
  } from "@/generated/types.gen";
  import { localizePath } from "@/locales/locale";
  import * as m from "@/locales/messages.gen";
  import Button from "@/ui/actions/Button.svelte";
  import Heading from "@/ui/content/Heading.svelte";
  import Link from "@/ui/content/Link.svelte";
  import MetaList from "@/ui/content/MetaList.svelte";
  import Text from "@/ui/content/Text.svelte";
  import Avatar from "@/ui/data/Avatar.svelte";
  import Card from "@/ui/data/Card.svelte";
  import Disclosure from "@/ui/data/Disclosure.svelte";
  import DescriptionList from "@/ui/data/DescriptionList.svelte";
  import SeriesChart from "@/ui/chart/SeriesChart.svelte";
  import EmptyState from "@/ui/feedback/EmptyState.svelte";
  import Notice from "@/ui/feedback/Notice.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Pagination from "@/ui/navigation/Pagination.svelte";
  import SegmentedControl from "@/ui/navigation/SegmentedControl.svelte";
  import PageHeader from "@/ui/patterns/PageHeader.svelte";
  import RelatedLinks from "@/ui/patterns/RelatedLinks.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import SplitLayout from "@/ui/patterns/SplitLayout.svelte";
  import BuildCard from "./BuildCard.svelte";
  import BuildTable from "./BuildTable.svelte";
  import { creatorRoute, type CreatorView } from "./creator-route";
  import { categoryLabel, creatorHref, recordHref } from "./presentation";

  /**
   * A creator's page: who they are, the records they hold, and their builds. A hidden
   * profile exposes nothing but its ID, so it renders only the notice saying so.
   *
   * Follow and moderation are POST forms answered by the page. `signInHref` is for anonymous
   * visitors, whose `viewer` is null. `moderation` carries the profile's ETag for staff who
   * may clear it; with `confirming`, the header asks before clearing.
   */
  type Props = {
    url: URL;
    profile: PublicAccountDetail;
    stats: CreatorStats | null;
    builds: { items: PublicBuildSummary[]; total: number } | null;
    view: CreatorView;
    pagination: Omit<ComponentProps<typeof Pagination>, "labels">;
    signInHref: string;
    moderation: { etag: string; confirming: boolean } | null;
  };
  let { url, profile, stats, builds, view, pagination, signInHref, moderation }: Props = $props();

  const nav = $derived(creatorRoute.at(url));
  const name = $derived(profile.display_name ?? profile.aliases?.[0]?.name ?? m.creatorUnnamed());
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
  const pastRecords = $derived(
    stats === null ? 0 : Math.max(stats.records_ever - stats.records_held.length, 0),
  );
  // Records beyond these sit in a disclosure, so a prolific holder's list stays short.
  const RECORDS_SHOWN = 6;
  // The chart summarizes every build, so later pages leave it out.
  const firstPage = $derived(Number(url.searchParams.get("page") ?? "1") <= 1);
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

  /** First and busiest years, and records ever held: what the counts above don't say. */
  function activityFacts(stats: CreatorStats) {
    const records = { term: m.creatorRecordsEver(), value: String(stats.records_ever) };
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
  }
  const providerLabels = {
    discord: m.creatorIdentityDiscord,
    java: m.creatorIdentityJava,
    bedrock: m.creatorIdentityBedrock,
  } satisfies Record<IdentityProvider, () => string>;
  const pageLabels = {
    nav: m.navPagination(),
    previous: m.commonPrevious(),
    next: m.commonNext(),
  };
</script>

{#snippet avatar()}
  <Avatar src={profile.avatar_url ?? null} {name} size="lg" />
{/snippet}

{#snippet details()}
  {#if meta.length > 0}<MetaList items={meta} />{/if}
{/snippet}

{#snippet actions()}
  {#if viewer?.is_self === true}
    <Button href={localizePath("/settings/profile")} variant="primary" icon={Pencil}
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
    {#if moderation !== null && !moderation.confirming}
      <Button href={nav.update({ confirm: "clear" })} variant="quiet">{m.creatorClear()}</Button>
    {/if}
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

{#snippet recordTiles(records: CreatorStats["records_held"])}
  <Layout as="ul" pattern="grid" gap="sm">
    {#each records as record (record.id)}
      <Card
        as="li"
        padding="sm"
        title={record.catalogue_name.formal.first_line}
        href={recordHref({ record_id: record.id, catalogue_name: record.catalogue_name })}
      >
        {#if record.catalogue_name.formal.second_line}
          <Text size="sm" tone="muted">{record.catalogue_name.formal.second_line}</Text>
        {/if}
      </Card>
    {/each}
  </Layout>
{/snippet}

{#snippet activity(stats: CreatorStats)}
  <Section title={m.creatorActivity()} surface>
    <DescriptionList size="sm" items={activityFacts(stats)} />
  </Section>
{/snippet}

{#snippet sidebar()}
  <Layout pattern="stack" gap="lg">
    {#if hasAbout}{@render about()}{/if}
    {#if stats !== null && (years.length > 0 || stats.records_ever > 0)}{@render activity(
        stats,
      )}{/if}
    {#if stats !== null && stats.collaborators.length > 0}{@render collaborators(
        stats.collaborators,
      )}{/if}
  </Layout>
{/snippet}

{#snippet collaborators(people: CreatorStats["collaborators"])}
  <Section title={m.creatorCollaborators()} surface>
    <Layout as="ul" pattern="stack" gap="sm">
      {#each people as person (person.account_id ?? person.name)}
        <Layout as="li" pattern="cluster" gap="xs" wrap={false}>
          <Avatar name={person.name} size="sm" />
          <Layout pattern="stack" gap="none">
            <Link href={creatorHref(person)} variant="standalone">{person.name}</Link>
            <Text size="sm" tone="muted"
              >{m.creatorSharedBuilds({ count: person.shared_builds })}</Text
            >
          </Layout>
        </Layout>
      {/each}
    </Layout>
  </Section>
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
                  href={localizePath(`/creators/${encodeURIComponent(alias.name)}`)}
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

{#snippet listings(stats: CreatorStats, builds: { items: PublicBuildSummary[] })}
  <Layout pattern="stack" gap="xl">
    <Section id="records" title={m.creatorRecordsHeld()}>
      <Layout pattern="stack" gap="sm">
        {#if stats.records_held.length === 0}
          <EmptyState icon={Trophy} title={m.creatorRecordsNone()} />
        {:else}
          {@render recordTiles(stats.records_held.slice(0, RECORDS_SHOWN))}
          {#if stats.records_held.length > RECORDS_SHOWN}
            <Disclosure
              summary={m.creatorRecordsMore({ count: stats.records_held.length - RECORDS_SHOWN })}
            >
              {@render recordTiles(stats.records_held.slice(RECORDS_SHOWN))}
            </Disclosure>
          {/if}
        {/if}
        <!-- Past records are only counted until the API lists them (api-gaps item 83). -->
        <Layout id="records-past">
          {#if pastRecords > 0}
            <Text size="sm" tone="muted">{m.creatorRecordsPast({ count: pastRecords })}</Text>
          {/if}
        </Layout>
      </Layout>
    </Section>

    <Section id="builds" title={m.navBuilds()}>
      {#snippet actions()}
        {#if builds.items.length > 0}
          <SegmentedControl
            label={m.creatorView()}
            items={[
              {
                label: m.creatorViewCards(),
                icon: LayoutGrid,
                href: nav.update({ view: null }),
                current: view === "cards",
              },
              {
                label: m.creatorViewTable(),
                icon: Table,
                href: nav.update({ view: "table" }),
                current: view === "table",
              },
            ]}
          />
        {/if}
      {/snippet}
      {#if builds.items.length === 0}
        <EmptyState icon={Blocks} title={m.creatorAccountBuildsEmpty()} />
      {:else}
        <Layout pattern="stack" gap="md">
          {#if years.length > 1 && firstPage}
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
              series={[
                {
                  id: "builds",
                  label: m.navBuilds(),
                  tone: 1,
                  points: yearPoints,
                },
              ]}
              labels={{ showData: m.catalogueShowData() }}
            />
          {/if}
          {#if view === "table"}
            <BuildTable
              builds={builds.items}
              caption={m.creatorBuildsTable({ name })}
              captionHidden
            />
          {:else}
            <Layout as="ul" pattern="grid">
              {#each builds.items as build (build.id)}
                <BuildCard {build} category={categoryLabel(build.category)} as="li" />
              {/each}
            </Layout>
          {/if}
          <Pagination {...pagination} labels={pageLabels} />
        </Layout>
      {/if}
    </Section>
  </Layout>
{/snippet}

{#if profile.hidden || stats === null || builds === null}
  <Layout pattern="stack" gap="lg">
    <PageHeader title={m.creatorHidden()} {actions} />
    <EmptyState icon={EyeOff} size="page" title={m.creatorHiddenDetail()} />
  </Layout>
{:else}
  <Layout pattern="stack" gap="xl">
    <Layout pattern="stack" gap="md">
      <PageHeader
        title={name}
        media={avatar}
        meta={meta.length > 0 ? details : undefined}
        {actions}
        notice={moderation?.confirming === true ? confirmClear : undefined}
      />
      <RelatedLinks
        label={m.creatorRelated()}
        items={[
          {
            label: m.creatorRelatedBuilds({ count: stats.build_count }),
            count: String(stats.build_count),
            href: "#builds",
            icon: Blocks,
          },
          {
            label: m.creatorRelatedRecords(),
            count: String(stats.records_held.length),
            href: "#records",
            icon: Trophy,
          },
          {
            label: m.creatorRelatedPast(),
            count: String(pastRecords),
            href: "#records-past",
            icon: History,
          },
        ]}
      />
    </Layout>
    <SplitLayout side="end" sidebarLabel={m.creatorDetails({ name })} {sidebar}>
      {@render listings(stats, builds)}
    </SplitLayout>
  </Layout>
{/if}
