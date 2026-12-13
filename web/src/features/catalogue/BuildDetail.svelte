<script lang="ts">
  import {
    buildRoute,
    buildIterationRoute,
    buildEditRoute,
    buildReportRoute,
    buildCategoryRoute,
  } from "@/navigation/builds";
  import BuildLabel from "./BuildLabel.svelte";
  import ListPlus from "@lucide/svelte/icons/list-plus";
  import Flag from "@lucide/svelte/icons/flag";
  import Shapes from "@lucide/svelte/icons/shapes";
  import GitBranchPlus from "@lucide/svelte/icons/git-branch-plus";
  import Pencil from "@lucide/svelte/icons/pencil";
  import History from "@lucide/svelte/icons/history";
  import Star from "@lucide/svelte/icons/star";
  import Trophy from "@lucide/svelte/icons/trophy";
  import { groupBy } from "es-toolkit";
  import type { Snippet } from "svelte";
  import type { BuildDetail, CreditRole } from "@/generated/types.gen";
  import { timeUnit } from "@/locales/durations";
  import { formatList, formatPartialDate } from "@/locales/format";
  import * as m from "@/locales/messages.gen";
  import { creditRoleLabel, recordFactLabel } from "@/locales/vocabulary.gen";
  import Button from "@/ui/actions/Button.svelte";
  import Link from "@/ui/content/Link.svelte";
  import Text from "@/ui/content/Text.svelte";
  import DescriptionList from "@/ui/data/DescriptionList.svelte";
  import Disclosure from "@/ui/data/Disclosure.svelte";
  import List from "@/ui/data/List.svelte";
  import ListItem from "@/ui/data/ListItem.svelte";
  import StatGroup from "@/ui/data/StatGroup.svelte";
  import { buildsRoute } from "./builds-route";
  import { categoryName, categoryRecordsHref, contendersHref } from "./category-links";
  import Chip from "@/ui/feedback/Chip.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Menu from "@/ui/overlays/Menu.svelte";
  import PageHeader from "@/ui/patterns/PageHeader.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import BuildMedia from "./BuildMedia.svelte";
  import BuildVersions from "./BuildVersions.svelte";
  import CreatorLinks from "./CreatorLinks.svelte";
  import RecordRow from "./RecordRow.svelte";
  import {
    buildSize,
    buildVolume,
    catalogueVolume,
    buildName,
    editionLabel,
    galleryItem,
    measurement,
    openingFormula,
    timing,
  } from "./presentation";

  /**
   * A build's page: its media, headline timings and size, the records it holds and held,
   * the releases it works in, its specifications, credits, downloads, and the server that
   * sponsors it. The page supplies the media gallery, version forms and collection picker.
   * The favourite star posts to this page or links to sign-in for anonymous visitors.
   *
   * A submission page shows the build under review with a status `notice` above the title,
   * `records` in place of the records it holds, and its review as `children` right after them,
   * ahead of the reference sections reviewers rarely need first.
   */
  type Props = {
    build: BuildDetail;
    favourite?: boolean | { signInHref: string };
    collectionHref?: string;
    collections?: Snippet;
    media?: Snippet;
    versions?: Snippet;
    notice?: Snippet;
    records?: Snippet;
    children?: Snippet;
  };
  let {
    build,
    favourite,
    collectionHref,
    collections,
    media,
    versions,
    notice,
    records: recordsSection,
    children,
  }: Props = $props();
  // The categories the build competes in, one per edition. Editions are named only when the
  // build has more than one; the breadcrumbs lead to the first category's builds.
  const categories = $derived(build.record_categories ?? []);
  const named = $derived(categories.length > 1);
  const breadcrumbs = $derived.by(() => {
    const [first] = categories;
    if (first === undefined) return undefined;
    const name = categoryName(first);
    return {
      label: m.catalogueCategoryLinks(),
      items: [
        { label: m.navBuilds(), href: buildsRoute.href() },
        {
          label: named
            ? m.catalogueCategoryNameInEdition({ name, edition: editionLabel(first.edition) })
            : name,
          href: contendersHref(first),
        },
        { label: buildName(build) },
      ],
    };
  });
  // A creator's name heads the page, so the catalogue name moves to the description.
  const subtitle = $derived(
    build.given_name == null
      ? build.catalogue_name.formal.second_line
      : build.catalogue_name.inline,
  );
  const details = $derived(build.details);
  const timings = $derived.by(() => {
    const items = [
      {
        label: m.buildOpening(),
        value: build.opening_time,
        approximate: build.opening_time_approximate,
      },
      {
        label: m.buildClosing(),
        value: build.closing_time,
        approximate: build.closing_time_approximate,
      },
    ];
    if ("visible_opening_time" in details) {
      items.push(
        {
          label: m.buildVisibleOpening(),
          value: details.visible_opening_time,
          approximate: details.visible_opening_time_approximate,
        },
        {
          label: m.buildVisibleClosing(),
          value: details.visible_closing_time,
          approximate: details.visible_closing_time_approximate,
        },
        {
          label: m.buildOpeningReset(),
          value: details.opening_reset_time ?? null,
          approximate: details.opening_reset_time_approximate,
        },
        {
          label: m.buildClosingReset(),
          value: details.closing_reset_time ?? null,
          approximate: details.closing_reset_time_approximate,
        },
      );
    }
    if ("extension_time" in details) {
      items.push(
        { label: m.buildExtension(), value: details.extension_time, approximate: false },
        { label: m.buildRetraction(), value: details.retraction_time, approximate: false },
        {
          label: recordFactLabel("extension_reset"),
          value: details.extension_reset_time,
          approximate: false,
        },
        {
          label: recordFactLabel("retraction_reset"),
          value: details.retraction_reset_time,
          approximate: false,
        },
      );
    }
    const unit = timeUnit(items.map((item) => item.value));
    return items
      .filter((item) => item.value !== null)
      .map((item) => ({ label: item.label, value: timing(item.value, unit, item.approximate) }));
  });
  const parameterization = $derived(
    "parameterization" in details ? details.parameterization : null,
  );
  const branches = $derived(parameterization?.branches ?? []);
  const volume = $derived(catalogueVolume(build));
  const calculatedVolume = $derived(buildVolume(build.dimensions));
  const headline = $derived([
    ...timings,
    ...(Object.values(build.dimensions).some((axis) => axis !== null)
      ? [
          {
            label: parameterization ? m.buildSampleDimensions() : m.buildDimensions(),
            value: measurement(buildSize(build.dimensions), build.dimensions_approximate),
          },
        ]
      : []),
    ...(volume === null
      ? []
      : [
          {
            label: parameterization ? m.buildSampleVolume() : m.catalogueVolume(),
            value: volume,
          },
        ]),
  ]);
  const specifications = $derived([
    ...("door_dimensions" in details
      ? [{ term: m.buildDoorSize(), value: buildSize(details.door_dimensions), numeric: true }]
      : []),
    ...("extension_length" in details && details.extension_length !== null
      ? [{ term: m.buildExtensionLength(), value: String(details.extension_length), numeric: true }]
      : []),
    ...("extender_type" in details && details.extender_type !== null
      ? [{ term: m.buildExtenderType(), value: details.extender_type }]
      : []),
    ...("orientation" in details && details.orientation !== null
      ? [{ term: m.buildOrientation(), value: details.orientation }]
      : []),
    ...("patterns" in details && details.patterns.length > 0
      ? [{ term: m.buildPatterns(), value: formatList(details.patterns) }]
      : []),
    ...(build.completed != null && build.completed !== ""
      ? [{ term: m.buildCompleted(), value: completed(build.completed, build.completion_evidence) }]
      : []),
    // Creators are already named under the title; other roles, and creators' own words for
    // their part, are listed here.
    ...Object.entries(
      groupBy(
        (build.credits ?? []).filter(
          (credit) => credit.role !== "creator" || credit.display_role != null,
        ),
        (credit) => credit.role,
      ),
    ).map(([role, credits]) => ({
      term: creditRoleLabel(role as CreditRole),
      value: formatList(
        credits.map((credit) =>
          credit.display_role == null
            ? credit.name
            : m.buildCreditPart({ name: credit.name, part: credit.display_role }),
        ),
      ),
    })),
    ...[
      {
        term: m.buildWiringPlacementRestrictions(),
        values: build.restrictions.wiring_placement_restrictions,
      },
      { term: m.buildAnimationRestrictions(), values: build.restrictions.animated_restrictions },
      { term: m.buildComponentRestrictions(), values: build.restrictions.component_restrictions },
      {
        term: m.buildMiscellaneousRestrictions(),
        values: build.restrictions.miscellaneous_restrictions,
      },
    ].flatMap(({ term, values }) =>
      values !== undefined && values.length > 0 ? [{ term, value: formatList(values) }] : [],
    ),
  ]);
  // Headline records come first. The rest follow from them, or are past, so they wait behind
  // a disclosure: a build with many restrictions holds many narrower records.
  const held = $derived(build.records_held ?? []);
  const former = $derived(build.records_former ?? []);
  const headlines = $derived(held.filter((record) => record.headline));
  const otherRecords = $derived([
    ...held.filter((record) => !record.headline).map((record) => ({ record, former: false })),
    ...former.map((record) => ({ record, former: true })),
  ]);
  const relatedRecords = $derived([
    ...(held.length > 0
      ? [{ label: m.catalogueRelatedRecords(), href: "#build-records", icon: Trophy }]
      : []),
    ...(former.length > 0
      ? [{ label: m.catalogueRelatedPast(), href: "#build-records", icon: History }]
      : []),
  ]);
  // A date reads as precisely as it was given; older free-text notes read as written.
  function completed(when: string, evidence: string | null | undefined): string {
    const date = formatPartialDate(when) ?? when;
    return evidence != null && evidence !== ""
      ? m.buildCompletedEvidence({ date, evidence })
      : date;
  }
  // Links are untrusted input: only HTTPS ones are offered, named by their file.
  const external = (url: string) =>
    URL.canParse(url) && url.startsWith("https://") ? [new URL(url)] : [];
  const downloads = $derived(
    [...build.links.world_downloads, ...build.links.schematics].flatMap(external),
  );
  // Videos the gallery cannot play stay links.
  const videos = $derived(
    build.media
      .filter((media) => media.kind === "video" && galleryItem(media) === null)
      .flatMap((media) => external(media.url)),
  );
  const fileName = (url: URL) => {
    const name = url.pathname.split("/").at(-1) ?? "";
    return name === "" ? url.host : name;
  };
  const website = $derived(external(build.sponsor?.website_url ?? "")[0]);
  const history = $derived([
    ...(build.submitted_at != null
      ? [{ term: m.buildSubmitted(), value: m.catalogueDate({ date: build.submitted_at }) }]
      : []),
    ...(build.approved_at != null
      ? [{ term: m.buildApproved(), value: m.catalogueDate({ date: build.approved_at }) }]
      : []),
    ...(build.last_edited
      ? [{ term: m.buildLastEdited(), value: m.catalogueDate({ date: build.last_edited.at }) }]
      : []),
  ]);
</script>

{#snippet creators()}<CreatorLinks creators={build.creators} />{/snippet}

<Layout pattern="stack" gap="xl">
  <PageHeader
    description={subtitle ?? undefined}
    byline={build.creators.length > 0 ? creators : undefined}
    {breadcrumbs}
    {notice}
    related={recordsSection || relatedRecords.length === 0
      ? undefined
      : { label: m.buildRelated(), items: relatedRecords }}
  >
    {#snippet title()}<BuildLabel {build} formal subtitle={false} />{/snippet}
    {#snippet meta()}
      {#if build.original_message_url}
        <Text as="span" size="sm"
          ><Link href={build.original_message_url} externalLabel={m.catalogueExternal()}
            >{m.buildOriginalMessage()}</Link
          ></Text
        >
      {/if}
    {/snippet}
    {#snippet actions()}
      {#if build.status === "approved" && typeof favourite === "object"}
        <Button
          href={favourite.signInHref}
          variant="quiet"
          icon={Star}
          iconOnly
          label={m.favouritesAdd()}
        />
      {:else if build.status === "approved" && favourite !== undefined}
        <form method="post">
          <input type="hidden" name="build_id" value={build.id} />
          <Button
            type="submit"
            name="favourite"
            value={favourite === true ? "remove" : "add"}
            variant="quiet"
            icon={Star}
            iconOnly
            iconClass={favourite === true ? "fill-favourite text-favourite" : undefined}
            label={favourite === true ? m.favouritesAdded() : m.favouritesAdd()}
          />
        </form>
      {/if}
      {#if build.viewer && build.viewer.edit_mode !== "unavailable"}
        <form method="post" action={buildEditRoute({ id: build.id }).href()}>
          <Button type="submit" icon={Pencil}>
            {build.viewer.edit_mode === "propose" ? m.submissionEdit() : m.submissionEditBuild()}
          </Button>
        </form>
      {/if}
      {#if build.status === "approved"}
        <Menu
          nojs
          label={m.catalogueMore()}
          trigger={{ label: m.catalogueMore() }}
          items={[
            ...(collectionHref !== undefined
              ? [{ label: m.collectionsAddAction(), href: collectionHref, icon: ListPlus }]
              : []),
            ...(build.viewer && build.viewer.edit_mode !== "unavailable"
              ? [
                  {
                    label: m.buildIterationSubmit(),
                    href: buildIterationRoute({ id: build.id }).href(),
                    icon: GitBranchPlus,
                  },
                ]
              : []),
            ...(build.viewer?.can_change_category === true
              ? [
                  {
                    label: m.buildCategoryChange(),
                    href: buildCategoryRoute({ id: build.id }).href(),
                    icon: Shapes,
                  },
                ]
              : []),
            {
              label: m.buildReport(),
              href: buildReportRoute({ id: build.id }).href(),
              icon: Flag,
            },
          ]}
        />
        {@render collections?.()}
      {/if}
    {/snippet}
  </PageHeader>
  {#if build.predecessor_id}
    <Section title={m.buildIterationChanges()}>
      <Link href={buildRoute({ id: build.predecessor_id }).href()}
        >{m.buildIterationBasedOn({ id: build.predecessor_id })}</Link
      >
      <p>{build.iteration_note}</p>
      {#each build.measurement_changes ?? [] as change (change.label)}
        <p>
          {change.label} · {change.before ?? m.buildIterationNew()} → {change.after ??
            m.buildTimingUnknown()}
          {change.unit === "blocks" ? m.draftUnitBlocks() : m.draftUnitGameTicks()}
        </p>
      {/each}
    </Section>
  {/if}
  {#if build.successor_ids?.length}
    <Section title={m.buildIterationList()}>
      {#each build.successor_ids as id (id)}<Link href={buildRoute({ id }).href()}
          >{m.buildIterationBuild({ id })}</Link
        >{/each}
    </Section>
  {/if}
  <Layout pattern="grid" min="card-wide" gap="xl" class="@container">
    <div class="min-w-0">
      {#if media}
        {@render media()}
      {:else}
        <BuildMedia {build} />
      {/if}
    </div>
    <Layout pattern="stack" gap="lg">
      {#if build.volume_conflict && calculatedVolume !== null && build.reported_volume != null}
        <Text size="sm" tone="warning">
          {m.buildVolumeDiscrepancy({
            calculated: calculatedVolume,
            submitted: build.reported_volume,
          })}
        </Text>
      {/if}
      <StatGroup layout="inline" items={headline} />
      {#each branches as branch, index (index)}
        {@const opening = openingFormula(branch)}
        {#if opening !== null || branch.build_dimensions != null || branch.volume != null}
          <Layout pattern="stack" gap="xs">
            {#if branch.label != null || branches.length > 1}
              <Text weight="semibold"
                >{branch.label ?? m.buildConfiguration({ number: index + 1 })}</Text
              >
            {/if}
            {#if branch.domain}<Text size="sm">{branch.domain}</Text>{/if}
            <StatGroup
              layout="inline"
              items={[
                ...(opening === null ? [] : [{ label: m.buildOpeningFormulas(), value: opening }]),
                ...(branch.build_dimensions
                  ? [{ label: m.buildDimensions(), value: buildSize(branch.build_dimensions) }]
                  : []),
                ...(branch.volume != null
                  ? [{ label: m.catalogueVolume(), value: branch.volume }]
                  : []),
              ]}
            />
          </Layout>
        {/if}
      {/each}
      {#each parameterization?.parameters ?? [] as parameter (parameter.name)}
        {#if parameter.meaning}<Text size="sm">{parameter.name} = {parameter.meaning}</Text>{/if}
      {/each}
      {#if build.description}
        <Text class="whitespace-pre-line">{build.description}</Text>
      {/if}
      {#if build.tags.length > 0}
        <Layout as="ul" pattern="cluster" gap="xs" aria-label={m.buildTags()}>
          {#each build.tags as tag (tag.key)}
            <li>
              <Chip size="xs">
                {tag.value === null || typeof tag.value === "boolean"
                  ? tag.name
                  : m.buildTagValue({
                      name: tag.name,
                      value: tag.unit === null ? tag.value : `${tag.value} ${tag.unit}`,
                    })}
              </Chip>
            </li>
          {/each}
        </Layout>
      {/if}
      {#if (build.unofficial_tags ?? []).length > 0}
        <Layout pattern="cluster" gap="xs">
          <Text size="sm" tone="muted">{m.buildUnofficialTags()}</Text>
          <Layout as="ul" pattern="cluster" gap="xs" aria-label={m.buildUnofficialTags()}>
            {#each build.unofficial_tags ?? [] as name (name)}
              <li><Chip size="xs" tone="muted">{name}</Chip></li>
            {/each}
          </Layout>
        </Layout>
      {/if}
    </Layout>
  </Layout>
  {#if recordsSection}
    {@render recordsSection()}
  {:else if held.length > 0 || former.length > 0}
    <Section id="build-records" title={m.buildRecords()}>
      {#snippet actions()}
        {#each categories as search (search.edition)}
          <Text as="span" size="sm"
            ><Link href={categoryRecordsHref(search)}
              >{named
                ? m.buildCategoryRecordsInEdition({ edition: editionLabel(search.edition) })
                : m.buildCategoryRecords()}</Link
            ></Text
          >
        {/each}
      {/snippet}
      <Layout pattern="stack" gap="sm">
        {#if headlines.length > 0}
          <List>
            {#each headlines as record (record.record_id)}
              <RecordRow {record} />
            {/each}
          </List>
        {/if}
        {#if otherRecords.length > 0}
          <Disclosure summary={m.buildRecordsMore()} open={headlines.length === 0}>
            <List>
              {#each otherRecords as { record, former } (record.record_id)}
                <RecordRow {record} {former} />
              {/each}
            </List>
          </Disclosure>
        {/if}
      </Layout>
    </Section>
  {/if}
  {@render children?.()}
  {#if versions}
    {@render versions()}
  {:else}
    <BuildVersions {build} />
  {/if}
  {#if specifications.length > 0}
    <Section title={m.buildSpecifications()}>
      <DescriptionList layout="grid" items={specifications} />
    </Section>
  {/if}
  {#if downloads.length > 0 || videos.length > 0}
    <Section title={m.buildDownloads()}>
      <List>
        {#each downloads as url (url.href)}
          <ListItem
            title={fileName(url)}
            href={url.href}
            description={url.host}
            density="compact"
          />
        {/each}
        {#each videos as url (url.href)}
          <ListItem
            title={m.buildVideo()}
            href={url.href}
            description={url.host}
            density="compact"
          />
        {/each}
      </List>
    </Section>
  {/if}
  {#if build.sponsor}
    <Section title={m.buildSponsor()} surface>
      <Layout pattern="stack" gap="xs">
        <Text weight="semibold">{build.sponsor.display_name ?? build.sponsor.address ?? ""}</Text>
        {#if build.sponsor.address}<Text size="sm" tone="muted">{build.sponsor.address}</Text>{/if}
        {#if build.sponsor.description}<Text size="sm">{build.sponsor.description}</Text>{/if}
        {#if website}
          <Link href={website.href} variant="standalone" externalLabel={m.catalogueExternal()}>
            {website.host}
          </Link>
        {/if}
      </Layout>
    </Section>
  {/if}
  {#if history.length > 0}
    <DescriptionList layout="inline" size="sm" items={history} />
  {/if}
</Layout>
